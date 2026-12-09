"""Find documents the pipeline has already processed."""

import hashlib
import re
from pathlib import Path

from invoicebot.models import DocumentType, ExtractedDocument

# Legal words that don't help tell companies apart. The brief names Ltd, Pty and Inc.
LEGAL_SUFFIXES = frozenset({"ltd", "limited", "pty", "inc"})


def file_hash(path: Path) -> str:
    """Layer 2 of the duplicate check: the SHA-256 fingerprint of the PDF's bytes."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _words(text: str) -> list[str]:
    """Lowercase the text, turn punctuation into spaces, and split it into words."""
    return re.sub(r"[^\w\s]", " ", text.lower()).split()


def normalise_name(name: str) -> str:
    """Make company names comparable, e.g. "Cape Freight (Pty) Ltd" becomes "capefreight"."""
    return "".join(word for word in _words(name) if word not in LEGAL_SUFFIXES)


def normalise_number(number: str) -> str:
    """Make document numbers comparable, e.g. "INV-2026-00418" becomes "inv2026418"."""
    return "".join(re.sub(r"(?<!\d)0+(?=\d)", "", word) for word in _words(number))


def business_key(document: ExtractedDocument) -> str | None:
    """Layer 3 of the duplicate check: the same issuer, number and type means the same document."""
    # The brief says two POs with the same number from the same buyer are duplicates.
    is_po = document.document_type is DocumentType.PO
    issuer = document.client_name if is_po else document.supplier_name
    if not issuer or not document.document_number:
        return None
    return "|".join([
        normalise_name(issuer),
        normalise_number(document.document_number),
        document.document_type,
    ])
