"""Write the pipeline's three output files."""

import hashlib

from invoicebot.dedupe import RegistryEntry
from invoicebot.models import ExtractedDocument, ExtractionMethod, InvoiceLineRow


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
