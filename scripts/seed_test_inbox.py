"""Put the brief's test emails straight into the team's test Gmail inbox, for the full run.

Nothing is sent from anyone's account: each email is added to the inbox through the
Gmail API, unread, so the pipeline sees what it would see after real emails arrived.

  python scripts/seed_test_inbox.py --account TEST_INBOX_ADDRESS --dry-run   # show the plan
  python scripts/seed_test_inbox.py --account TEST_INBOX_ADDRESS             # add the emails
"""

from __future__ import annotations

import argparse
import io
import sys
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path

from googleapiclient.http import MediaIoBaseUpload
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# invoicebot is found through src/, so these imports come after the line above.
from invoicebot.config import UNREAD_EMAIL_QUERY
from invoicebot.gmail_client import GmailClient

SAMPLES = ROOT / "sample_data"
SENDER = "InvoiceBot test data <test-data@invoicebot.example>"  # .example addresses can't belong to anyone


@dataclass(frozen=True)
class SeedEmail:
    """One email for the test inbox: its subject and the files attached to it."""

    subject: str
    attachments: tuple[str, ...] = ()


# The brief's mix: all 15 samples, two PDFs in one email, emails without a PDF, and a
# forwarded copy. In this order, a minute apart, so every original arrives before its copies.
EMAILS = [
    SeedEmail("Invoice, layout A (sample 1)", ("sample_01_invoice_layout_a.pdf",)),
    SeedEmail(
        "Two invoices (samples 2 and 3)",
        ("sample_02_invoice_layout_b.pdf", "sample_03_invoice_layout_c.pdf"),
    ),
    SeedEmail("Invoice, layout D (sample 4)", ("sample_04_invoice_layout_d.pdf",)),
    SeedEmail("Invoice with 24 lines (sample 5)", ("sample_05_multipage_24_lines.pdf",)),
    SeedEmail("Scanned invoice (sample 6)", ("sample_06_scanned_invoice.pdf",)),
    SeedEmail("Purchase order (sample 7)", ("sample_07_purchase_order.pdf",)),
    SeedEmail("Invoice with a PO number (sample 8)", ("sample_08_invoice_with_po_reference.pdf",)),
    SeedEmail("Question about next week's deliveries"),  # no attachment
    SeedEmail("Copy of the first invoice (sample 9)", ("sample_09_exact_duplicate_of_01.pdf",)),
    SeedEmail("First invoice, exported again (sample 10)", ("sample_10_reexported_duplicate_of_01.pdf",)),
    SeedEmail("Same number, other supplier (sample 11)", ("sample_11_same_number_other_supplier.pdf",)),
    SeedEmail("Signed contract", ("signed_contract.docx",)),  # only a Word file
    SeedEmail("Credit note (sample 12)", ("sample_12_credit_note.pdf",)),
    SeedEmail("Our new services (sample 13)", ("sample_13_marketing_flyer.pdf",)),
    SeedEmail("Invoice with a wrong total (sample 14)", ("sample_14_wrong_total.pdf",)),
    SeedEmail("Delivery photo", ("delivery_photo.png",)),  # only a picture
    SeedEmail("Invoice in euros (sample 15)", ("sample_15_foreign_currency_eur.pdf",)),
    SeedEmail("Fwd: Invoice, layout A (sample 1)", ("sample_01_invoice_layout_a.pdf",)),  # same bytes
]


def _signed_contract() -> bytes:
    """A small but real .docx. A Word file is a zip of three XML files."""
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="word/document.xml" Type='
            '"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"/>'
            "</Relationships>"
        ),
        "word/document.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Service contract. A test file, not an invoice.</w:t></w:r></w:p></w:body>"
            "</w:document>"
        ),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as docx:
        for name, xml in parts.items():
            docx.writestr(zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0)), xml)
    return buffer.getvalue()


def _delivery_photo() -> bytes:
    """A small but real .png: a plain grey picture."""
    buffer = io.BytesIO()
    Image.new("RGB", (160, 120), (200, 200, 200)).save(buffer, format="PNG")
    return buffer.getvalue()


# The two files that aren't samples: their MIME type, and how to make them.
EXTRAS = {
    "signed_contract.docx": (
        "application", "vnd.openxmlformats-officedocument.wordprocessingml.document", _signed_contract,
    ),
    "delivery_photo.png": ("image", "png", _delivery_photo),
}


def _attachment(name: str) -> tuple[bytes, str, str]:
    """A file's bytes and MIME type: one of the sample PDFs, or one of the extras."""
    if name in EXTRAS:
        maintype, subtype, make = EXTRAS[name]
        return make(), maintype, subtype
    return (SAMPLES / name).read_bytes(), "application", "pdf"


def build_messages(account: str, start: datetime | None = None) -> list[EmailMessage]:
    """Every test email, a minute apart and oldest first, addressed to the test inbox."""
    start = start or datetime.now(timezone.utc) - timedelta(minutes=len(EMAILS) + 5)
    messages = []
    for place, email in enumerate(EMAILS):
        message = EmailMessage()
        message["From"] = SENDER
        message["To"] = account
        message["Subject"] = email.subject
        message["Date"] = format_datetime(start + timedelta(minutes=place))
        message["Message-ID"] = make_msgid(domain="invoicebot.example")
        message.set_content(f"Test email for the InvoiceBot full run: {email.subject}.")
        for name in email.attachments:
            data, maintype, subtype = _attachment(name)
            message.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
        messages.append(message)
    return messages


def seed(service, account: str, allow_existing: bool = False) -> int:
    """Add every test email to the inbox, unread. Returns how many were added."""
    # The pipeline labels every unread email in the account it signs in to, so check it's the test inbox.
    signed_in = service.users().getProfile(userId="me").execute()["emailAddress"]
    if signed_in.lower() != account.lower():
        raise SystemExit(
            f"Signed in as {signed_in}, not {account}, so nothing was added. "
            "Delete token.json and sign in with the test inbox."
        )
    # Old unread emails would be read by the pipeline too, and mixed into the results.
    waiting = service.users().messages().list(userId="me", q=UNREAD_EMAIL_QUERY).execute().get("messages", [])
    if waiting and not allow_existing:
        raise SystemExit(
            f"The inbox already has {len(waiting)} unread email(s) the pipeline would read, "
            "so nothing was added. Clear them first, or add --allow-existing."
        )
    messages = build_messages(account)
    for message in messages:
        upload = MediaIoBaseUpload(io.BytesIO(message.as_bytes(policy=policy.SMTP)), mimetype="message/rfc822")
        service.users().messages().insert(
            userId="me",
            body={"labelIds": ["INBOX", "UNREAD"]},
            media_body=upload,
            internalDateSource="dateHeader",  # Gmail orders them by their Date lines
        ).execute()
        print(f"Added: {message['Subject']}")
    return len(messages)


def print_plan(account: str) -> None:
    """Show every email that would be added, without signing in to Gmail."""
    for message in build_messages(account):
        files = [part.get_filename() for part in message.iter_attachments()]
        size = len(message.as_bytes(policy=policy.SMTP)) // 1024
        print(f"{message['Date']} | {message['Subject']} | {', '.join(files) or 'no attachment'} | {size} KB")
    print(f"{len(EMAILS)} emails for {account}. This was a dry run, so nothing was added.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Add the brief's test emails to the test Gmail inbox.")
    parser.add_argument("--account", required=True,
                        help="The test inbox's address. Nothing is added if you're signed in as anyone else.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show the emails without signing in or adding anything.")
    parser.add_argument("--allow-existing", action="store_true",
                        help="Add the emails even if the inbox already has unread emails.")
    args = parser.parse_args(argv)
    if args.dry_run:
        print_plan(args.account)
        return
    service = GmailClient().authenticate()  # opens a browser to sign in the first time
    added = seed(service, args.account, args.allow_existing)
    print(f"Added {added} emails to {args.account}, all unread.")


if __name__ == "__main__":
    main()
