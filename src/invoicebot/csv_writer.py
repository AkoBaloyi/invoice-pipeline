"""Write the pipeline's three output files."""

import csv
import hashlib
from pathlib import Path

from invoicebot.config import PROJECT_ROOT
from invoicebot.dedupe import RegistryEntry
from invoicebot.models import ExtractedDocument, ExtractionMethod, InvoiceLineRow

# The brief's main output. output/ is in .gitignore.
INVOICE_LINES_PATH = PROJECT_ROOT / "output" / "invoice_lines.csv"
INVOICE_LINES_COLUMNS = list(InvoiceLineRow.model_fields)  # the brief's 31 columns, in its order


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


def _saved_record_ids(path: Path) -> set[str]:
    """The record IDs already in the file, so they aren't written twice."""
    if not path.exists():
        return set()
    with path.open(newline="", encoding="utf-8") as file:
        return {row["record_id"] for row in csv.DictReader(file)}


def write_invoice_lines(rows: list[InvoiceLineRow], path: Path = INVOICE_LINES_PATH) -> int:
    """Add rows to the CSV and return how many were new. A row already in the file is skipped."""
    # Skipping by record ID means a second run adds nothing, even if a crash stopped the last
    # run after its rows were written but before the registry heard about them.
    saved = _saved_record_ids(path)
    is_new_file = not path.exists() or path.stat().st_size == 0  # an empty file still needs a header
    path.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with path.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=INVOICE_LINES_COLUMNS)
        if is_new_file:
            writer.writeheader()
        for row in rows:
            if row.record_id in saved:
                continue
            writer.writerow(row.model_dump(mode="json"))  # dates, amounts and types as plain text
            saved.add(row.record_id)
            added += 1
    return added
