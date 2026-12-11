"""Business rules a document must pass before it can be saved."""

import logging
from datetime import date
from decimal import Decimal
from enum import StrEnum

from invoicebot.dedupe import normalise_name, normalise_number
from invoicebot.models import DocumentType, ExtractedDocument

# Moji's setup_logger() in logger.py sends these messages to logs/pipeline.log and the terminal.
logger = logging.getLogger(__name__)

# The brief allows amounts to differ by up to two cents, because of rounding.
TOLERANCE = Decimal("0.02")


class ReasonCode(StrEnum):
    """Why a document goes to the review queue instead of the CSV."""

    NOT_AN_INVOICE = "NOT_AN_INVOICE"
    MISSING_DOCUMENT_NUMBER = "MISSING_DOCUMENT_NUMBER"
    MISSING_SUPPLIER = "MISSING_SUPPLIER"
    MISSING_CLIENT = "MISSING_CLIENT"
    INVALID_DATE = "INVALID_DATE"
    INVALID_CURRENCY = "INVALID_CURRENCY"
    NO_LINE_ITEMS = "NO_LINE_ITEMS"
    MISSING_TOTALS = "MISSING_TOTALS"
    LINE_TOTAL_MISMATCH = "LINE_TOTAL_MISMATCH"
    SUBTOTAL_MISMATCH = "SUBTOTAL_MISMATCH"
    TOTAL_MISMATCH = "TOTAL_MISMATCH"
    INVALID_SIGN = "INVALID_SIGN"


def check_document_number(document: ExtractedDocument) -> ReasonCode | None:
    """Rule 1: the document must have a number."""
    # Cleaned the way the duplicate check cleans it, so a number like "--/--" counts as missing.
    if not normalise_number(document.document_number or ""):
        return ReasonCode.MISSING_DOCUMENT_NUMBER
    return None


def check_supplier(document: ExtractedDocument) -> ReasonCode | None:
    """The supplier is needed for the duplicate check and for the CSV row."""
    if not normalise_name(document.supplier_name or ""):  # a name like "(Pty) Ltd" counts as missing
        return ReasonCode.MISSING_SUPPLIER
    return None


def check_client(document: ExtractedDocument) -> ReasonCode | None:
    """A PO's duplicate check uses its buyer, so a PO needs one. Other documents don't."""
    if document.document_type is DocumentType.PO and not normalise_name(document.client_name or ""):
        return ReasonCode.MISSING_CLIENT
    return None


def check_dates(document: ExtractedDocument, today: date) -> ReasonCode | None:
    """Rule 2: no missing or future document date, and no due date before it."""
    if document.document_date is None or document.document_date > today:
        return ReasonCode.INVALID_DATE
    if document.due_date is not None and document.due_date < document.document_date:
        return ReasonCode.INVALID_DATE
    return None


def check_currency(document: ExtractedDocument) -> ReasonCode | None:
    """Rule 6: a currency must be given. The model already refuses codes not on the ISO list."""
    if document.currency is None:
        return ReasonCode.INVALID_CURRENCY
    return None


def check_lines_present(document: ExtractedDocument) -> ReasonCode | None:
    """The CSV has one row per line, so a document with no lines has nothing to write."""
    if not document.lines:
        return ReasonCode.NO_LINE_ITEMS
    return None


def check_totals_present(document: ExtractedDocument) -> ReasonCode | None:
    """The CSV row needs all three totals. A printed tax of 0.00 counts, a missing one doesn't."""
    if None in (document.subtotal, document.tax_total, document.grand_total):
        return ReasonCode.MISSING_TOTALS
    return None


def amounts_match(first: Decimal, second: Decimal) -> bool:
    """True when two amounts are no more than two cents apart."""
    return abs(first - second) <= TOLERANCE


def check_line_totals(document: ExtractedDocument) -> ReasonCode | None:
    """Rule 3: on every line, quantity x unit price - discount = line total."""
    for line in document.lines:
        expected = line.quantity * line.unit_price - (line.line_discount or 0)
        if not amounts_match(expected, line.line_total):
            return ReasonCode.LINE_TOTAL_MISMATCH
    return None


def check_subtotal(document: ExtractedDocument) -> ReasonCode | None:
    """Rule 4: the line totals add up to the subtotal."""
    if document.subtotal is None or not document.lines:
        return None
    lines_added_up = sum(line.line_total for line in document.lines)
    if not amounts_match(lines_added_up, document.subtotal):
        return ReasonCode.SUBTOTAL_MISMATCH
    return None


def check_grand_total(document: ExtractedDocument) -> ReasonCode | None:
    """Rule 5: subtotal + tax = grand total."""
    if None in (document.subtotal, document.tax_total, document.grand_total):
        return None
    if not amounts_match(document.subtotal + document.tax_total, document.grand_total):
        return ReasonCode.TOTAL_MISMATCH
    return None


def check_sign(document: ExtractedDocument) -> ReasonCode | None:
    """A credit note's grand total can't be above 0, and an invoice's or PO's can't be below 0."""
    # Lines aren't checked, because a credit note can print -1 x 100 or 1 x -100.
    if document.grand_total is None:
        return None
    is_credit_note = document.document_type is DocumentType.CREDIT_NOTE
    if is_credit_note and document.grand_total > 0:
        return ReasonCode.INVALID_SIGN
    if not is_credit_note and document.grand_total < 0:
        return ReasonCode.INVALID_SIGN
    return None


def _log_and_return(document: ExtractedDocument, reasons: list[ReasonCode]) -> list[ReasonCode]:
    """Write the validator's answer to the pipeline log, then hand it back."""
    number = document.document_number or "(no number)"
    if reasons:  # a warning, because a person has to look at it
        logger.warning("%s %s needs review: %s", document.document_type, number, ", ".join(reasons))
    else:
        logger.info("%s %s passed every check.", document.document_type, number)
    return reasons


def reasons_for_review(document: ExtractedDocument, today: date) -> list[ReasonCode]:
    """Return every reason a person needs to check this document. An empty list means it passed."""
    if document.document_type is DocumentType.OTHER:
        return _log_and_return(document, [ReasonCode.NOT_AN_INVOICE])

    results = [
        check_document_number(document),
        check_supplier(document),
        check_client(document),
        check_dates(document, today),
        check_currency(document),
        check_lines_present(document),
        check_totals_present(document),
        check_line_totals(document),
        check_subtotal(document),
        check_grand_total(document),
        check_sign(document),
    ]
    return _log_and_return(document, [reason for reason in results if reason is not None])
