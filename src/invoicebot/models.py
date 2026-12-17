"""Pydantic models for the data that moves through the pipeline."""

import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
)

from invoicebot.currencies import ISO_4217_CODES


class DocumentType(StrEnum):
    """The kinds of document the AI can report."""

    INVOICE = "INVOICE"
    PO = "PO"
    CREDIT_NOTE = "CREDIT_NOTE"
    OTHER = "OTHER"


class ExtractionMethod(StrEnum):
    """How the PDF's text was read. Set by the extraction code."""

    TEXT = "TEXT"
    OCR = "OCR"
    OCR_AI = "OCR+AI"


ISO_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
PRINTED_AMOUNT = "Copy the amount exactly as printed on the document. Don't calculate it."


def _parse_iso_date(value: object) -> object:
    """Turn "YYYY-MM-DD" text into a date and reject any other text."""
    if isinstance(value, str):
        text = value.strip()
        if not ISO_DATE_PATTERN.fullmatch(text):
            raise ValueError("date must be written as YYYY-MM-DD")
        return date.fromisoformat(text)
    return value


IsoDate = Annotated[date, BeforeValidator(_parse_iso_date)]


def _check_currency(code: str) -> str:
    """Reject text that is not a currency code on the ISO 4217 list."""
    if code not in ISO_4217_CODES:
        raise ValueError(f"{code!r} is not an ISO 4217 currency code")
    return code


CurrencyCode = Annotated[str, AfterValidator(_check_currency)]


def _at_least_two_decimals(amount: Decimal) -> str:
    """Write an amount like the brief's 14500.00: at least two decimals, and never rounded."""
    amount = amount.normalize()  # drops zeros at the end, so 14500.000 becomes 14500
    if amount.as_tuple().exponent > -2:  # fewer than two decimals left
        amount = amount.quantize(Decimal("0.01"))  # 14500 becomes 14500.00
    return format(amount, "f")  # plain digits, so a tiny amount is never written like 1E-7


# An amount of money in the CSV. Only the way it's written changes, never its value.
Money = Annotated[Decimal, PlainSerializer(_at_least_two_decimals, when_used="json")]


class StrictModel(BaseModel):
    """Settings shared by every model in this file."""

    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        str_strip_whitespace=True,
    )


class LineItem(StrictModel):
    """One charge row on a document, as returned by the AI."""

    line_number: int = Field(ge=1)
    item_code: str | None = None
    description: str = Field(min_length=1)
    quantity: Decimal
    unit_of_measure: str | None = None
    unit_price: Decimal
    line_discount: Decimal | None = None
    line_tax_rate: Decimal | None = Field(
        default=None,
        ge=0,
        le=100,
        description="Tax rate as a percentage, e.g. 15.0 for 15%.",
    )
    line_total: Decimal = Field(description=PRINTED_AMOUNT)


class ExtractedDocument(StrictModel):
    """One document as returned by the AI: the header fields and every line item."""

    document_type: DocumentType = Field(
        description="Use OTHER for anything that is not an invoice, PO or credit note.",
    )
    document_number: str | None = Field(
        default=None,
        description="The document's own number. For a PO, this is the PO number.",
    )
    po_number: str | None = Field(
        default=None,
        description="The purchase order number, if one is printed.",
    )
    document_date: IsoDate | None = None
    due_date: IsoDate | None = None
    supplier_name: str | None = Field(
        default=None,
        description="The company selling the goods or services, on every type of document.",
    )
    supplier_tax_id: str | None = None
    supplier_address: str | None = None
    client_name: str | None = Field(
        default=None,
        description="The company buying the goods or services: the bill-to party.",
    )
    client_address: str | None = None
    currency: CurrencyCode | None = Field(
        default=None,
        description="Three-letter ISO 4217 code, e.g. ZAR, USD or EUR.",
    )
    subtotal: Decimal | None = Field(default=None, description=PRINTED_AMOUNT)
    tax_total: Decimal | None = Field(default=None, description=PRINTED_AMOUNT)
    grand_total: Decimal | None = Field(default=None, description=PRINTED_AMOUNT)
    shipment_ref: str | None = Field(
        default=None,
        description="Waybill, bill of lading or container number, if printed.",
    )
    confidence: Decimal | None = Field(
        default=None,
        ge=0,
        le=1,
        description="How sure you are of this extraction, from 0 to 1.",
    )
    lines: list[LineItem] = Field(default_factory=list)


# OTHER documents go to the review queue, so they can never become CSV rows.
RowDocumentType = Literal[DocumentType.INVOICE, DocumentType.PO, DocumentType.CREDIT_NOTE]


class InvoiceLineRow(StrictModel):
    """One row of output/invoice_lines.csv, with the columns in the brief's order.

    The pipeline builds these in Python, from an ExtractedDocument that has
    passed validation plus details only the pipeline knows.
    """

    record_id: str = Field(min_length=1)  # hash of the business key + line number

    # Document header, repeated on every row of the same document
    document_type: RowDocumentType
    document_number: str = Field(min_length=1)
    po_number: str | None = None
    document_date: IsoDate
    due_date: IsoDate | None = None
    supplier_name: str = Field(min_length=1)
    supplier_tax_id: str | None = None
    supplier_address: str | None = None
    client_name: str | None = None
    client_address: str | None = None

    # The line item
    line_number: int = Field(ge=1)
    item_code: str | None = None
    description: str = Field(min_length=1)
    quantity: Decimal
    unit_of_measure: str | None = None
    unit_price: Money
    line_discount: Money | None = None
    line_tax_rate: Decimal | None = Field(default=None, ge=0, le=100)
    line_total: Money

    # Document totals and references
    currency: CurrencyCode
    subtotal: Money
    tax_total: Money
    grand_total: Money
    shipment_ref: str | None = None

    # Set by the pipeline, never by the AI
    source_email_id: str = Field(min_length=1)
    source_filename: str = Field(min_length=1)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    extraction_method: ExtractionMethod
    confidence: Decimal | None = Field(default=None, ge=0, le=1)
    processed_at: AwareDatetime  # must carry a timezone; the pipeline uses UTC
