"""Business rules a document must pass before it can be saved."""

from enum import StrEnum

from invoicebot.models import DocumentType, ExtractedDocument


class ReasonCode(StrEnum):
    """Why a document goes to the review queue instead of the CSV."""

    NOT_AN_INVOICE = "NOT_AN_INVOICE"
    MISSING_DOCUMENT_NUMBER = "MISSING_DOCUMENT_NUMBER"
    MISSING_SUPPLIER = "MISSING_SUPPLIER"


def check_document_number(document: ExtractedDocument) -> ReasonCode | None:
    """Rule 1: the document must have a number."""
    if not document.document_number:
        return ReasonCode.MISSING_DOCUMENT_NUMBER
    return None


def check_supplier(document: ExtractedDocument) -> ReasonCode | None:
    """The supplier is needed for the duplicate check and for the CSV row."""
    if not document.supplier_name:
        return ReasonCode.MISSING_SUPPLIER
    return None


def reasons_for_review(document: ExtractedDocument) -> list[ReasonCode]:
    """Return every reason a person needs to check this document. An empty list means it passed."""
    if document.document_type is DocumentType.OTHER:
        return [ReasonCode.NOT_AN_INVOICE]

    results = [
        check_document_number(document),
        check_supplier(document),
    ]
    return [reason for reason in results if reason is not None]
