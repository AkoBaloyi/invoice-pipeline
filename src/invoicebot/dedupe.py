"""Find documents the pipeline has already processed."""

import csv
import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from invoicebot.config import PROJECT_ROOT
from invoicebot.models import DocumentType, ExtractedDocument

# Moji's setup_logger() in logger.py sends these messages to logs/pipeline.log and the terminal.
logger = logging.getLogger(__name__)

# Legal words that don't help tell companies apart. The brief names Ltd, Pty and Inc.
LEGAL_SUFFIXES = frozenset({"ltd", "limited", "pty", "inc"})

# Where the brief says to keep the registry. It's found from the project folder, so every run
# uses the same file, wherever it's started from. data/state/ is in .gitignore.
REGISTRY_PATH = PROJECT_ROOT / "data" / "state" / "processed_registry.csv"
REGISTRY_COLUMNS = [
    "message_id", "part_id", "source_filename", "file_sha256", "business_key", "processed_at",
]


def file_hash(path: Path) -> str:
    """Layer 2 of the duplicate check: the SHA-256 fingerprint of the PDF's bytes."""
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _words(text: str) -> list[str]:
    """Lowercase the text, turn punctuation (and _) into spaces, and split it into words."""
    return re.sub(r"[\W_]", " ", text.lower()).split()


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
    name = normalise_name(issuer or "")
    number = normalise_number(document.document_number or "")
    if not name or not number:  # missing, or nothing left after cleaning, like "(Pty) Ltd"
        return None
    return "|".join([name, number, document.document_type])


@dataclass(frozen=True)
class RegistryEntry:
    """One document that was saved to the CSV."""

    message_id: str
    part_id: str  # Gmail's ID for the attachment inside its email
    source_filename: str
    file_sha256: str
    business_key: str | None
    processed_at: datetime


class DuplicateLayer(StrEnum):
    """Which of the brief's three checks found the copy."""

    MESSAGE_ID = "MESSAGE_ID"
    FILE_HASH = "FILE_HASH"
    BUSINESS_KEY = "BUSINESS_KEY"


@dataclass(frozen=True)
class Duplicate:
    """A document that was already saved, and the check that found it."""

    layer: DuplicateLayer
    original: RegistryEntry


def _log_and_return(duplicate: Duplicate) -> Duplicate:
    """Write a match to the pipeline log, then hand it back."""
    if duplicate.layer is DuplicateLayer.MESSAGE_ID:  # main.py counts this as already processed
        logger.info("%s was already saved from this email.", duplicate.original.source_filename)
    else:
        logger.info("Copy of %s found by %s.", duplicate.original.source_filename, duplicate.layer)
    return duplicate


def _to_row(entry: RegistryEntry) -> dict[str, str]:
    """Turn an entry into text for the file. A missing business key is saved as an empty cell."""
    return {
        "message_id": entry.message_id,
        "part_id": entry.part_id,
        "source_filename": entry.source_filename,
        "file_sha256": entry.file_sha256,
        "business_key": entry.business_key or "",
        "processed_at": entry.processed_at.isoformat(),
    }


def _from_row(row: dict[str, str]) -> RegistryEntry:
    """Turn a row of the file back into an entry."""
    return RegistryEntry(
        message_id=row["message_id"],
        part_id=row["part_id"],
        source_filename=row["source_filename"],
        file_sha256=row["file_sha256"],
        business_key=row["business_key"] or None,
        processed_at=datetime.fromisoformat(row["processed_at"]),
    )


class Registry:
    """Every document already saved to the CSV, so a second run doesn't save it again."""

    def __init__(self, path: Path = REGISTRY_PATH) -> None:
        self.path = path
        self.entries: list[RegistryEntry] = []
        if path.exists():  # the first run has no file yet
            with path.open(newline="", encoding="utf-8") as file:
                self.entries = [_from_row(row) for row in csv.DictReader(file)]
        logger.info("Registry loaded with %d saved documents.", len(self.entries))

    def add(self, entry: RegistryEntry) -> None:
        """Remember a saved document, and write it to the registry file straight away."""
        # An empty file still needs a header, like one left behind by a crash.
        is_new_file = not self.path.exists() or self.path.stat().st_size == 0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=REGISTRY_COLUMNS)
            if is_new_file:
                writer.writeheader()
            writer.writerow(_to_row(entry))
        self.entries.append(entry)
        logger.info("Registry now remembers %s.", entry.source_filename)

    def match_email(self, message_id: str, part_id: str) -> Duplicate | None:
        """Layer 1: this attachment from this email. The part ID tells apart PDFs with the same name."""
        # Not Gmail's attachment ID, because Gmail can give the same attachment a new one each time.
        for entry in self.entries:
            if entry.message_id == message_id and entry.part_id == part_id:
                return _log_and_return(Duplicate(DuplicateLayer.MESSAGE_ID, entry))
        return None

    def match_file(self, file_sha256: str) -> Duplicate | None:
        """Layer 2: the same file, even under another name or in another email."""
        for entry in self.entries:
            if entry.file_sha256 == file_sha256:
                return _log_and_return(Duplicate(DuplicateLayer.FILE_HASH, entry))
        return None

    def match_business_key(self, business_key: str | None) -> Duplicate | None:
        """Layer 3: the same document, sent again as a different file."""
        if business_key is None:  # documents without a key can't be matched this way
            return None
        for entry in self.entries:
            if entry.business_key == business_key:
                return _log_and_return(Duplicate(DuplicateLayer.BUSINESS_KEY, entry))
        return None
