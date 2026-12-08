"""Business rules a document must pass before it can be saved."""

from enum import StrEnum

from invoicebot.models import DocumentType, ExtractedDocument


class ReasonCode(StrEnum):
    """Why a document goes to the review queue instead of the CSV."""

    NOT_AN_INVOICE = "NOT_AN_INVOICE"


def reasons_for_review(document: ExtractedDocument) -> list[ReasonCode]:
    """Return every reason a person needs to check this document. An empty list means it passed."""
    if document.document_type is DocumentType.OTHER:
        return [ReasonCode.NOT_AN_INVOICE]
    return []
