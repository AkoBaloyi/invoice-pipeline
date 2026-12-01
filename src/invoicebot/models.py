"""Pydantic models for the data that moves through the pipeline."""

import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


class DocumentType(StrEnum):
    """The kinds of document the AI can report."""

    INVOICE = "INVOICE"
    PO = "PO"
    CREDIT_NOTE = "CREDIT_NOTE"
    OTHER = "OTHER"


class ExtractionMethod(StrEnum):
    """How the PDF's text was read. Set by the extraction code, never by the AI."""

    TEXT = "TEXT"
    OCR = "OCR"
    OCR_AI = "OCR+AI"


ISO_DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")
PRINTED_AMOUNT = "Copy the amount exactly as printed on the document. Never calculate it."


def _parse_iso_date(value: object) -> object:
    """Turn "YYYY-MM-DD" text into a date and reject any other text.

    Without this, pydantic would read text like "1760400000" as a Unix
    timestamp and quietly turn it into a date.
    """
    if isinstance(value, str):
        text = value.strip()
        if not ISO_DATE_PATTERN.fullmatch(text):
            raise ValueError("date must be written as YYYY-MM-DD")
        return date.fromisoformat(text)
    return value


IsoDate = Annotated[date, BeforeValidator(_parse_iso_date)]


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
        description="Tax rate as a percentage, e.g. 15.0 for 15%.",
    )
    line_total: Decimal = Field(description=PRINTED_AMOUNT)


class ExtractedDocument(StrictModel):
    """One document as returned by the AI: the header fields and every line item.

    Validate the AI's reply with ExtractedDocument.model_validate_json(reply_text).
    Strict mode expects JSON text, so don't run json.loads() on the reply first.
    """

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
        description="Whoever issued the document. For a PO, the buyer.",
    )
    supplier_tax_id: str | None = None
    supplier_address: str | None = None
    client_name: str | None = Field(
        default=None,
        description="The bill-to party.",
    )
    client_address: str | None = None
    currency: str | None = Field(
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
