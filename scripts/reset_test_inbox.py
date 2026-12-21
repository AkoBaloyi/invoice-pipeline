"""Put the test inbox back to how it was before the full run, so the demo can run it live.

The pipeline's results move into a backup folder first, with a note of every test email's
labels and read state, so --restore can put everything back exactly as it was. Gemini's
cached answers in data/extraction_cache/ stay where they are, so the live run can reuse them
instead of calling Gemini again.

  python scripts/reset_test_inbox.py --account TEST_INBOX_ADDRESS --dry-run   # show the plan
  python scripts/reset_test_inbox.py --account TEST_INBOX_ADDRESS             # reset
  python scripts/reset_test_inbox.py --account TEST_INBOX_ADDRESS --restore data/backups/reset-...
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from email.utils import parseaddr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

# invoicebot and the seed script are found through the two lines above, so these come after them.
from invoicebot.config import LABELS
from invoicebot.csv_writer import DUPLICATES_LOG_PATH, INVOICE_LINES_PATH, REVIEW_QUEUE_PATH
from invoicebot.dedupe import REGISTRY_PATH
from invoicebot.gmail_client import GmailClient
from seed_test_inbox import EMAILS, SENDER

# Everything the pipeline writes that decides what the next run does.
OUTPUT_FILES = (INVOICE_LINES_PATH, DUPLICATES_LOG_PATH, REVIEW_QUEUE_PATH, REGISTRY_PATH)
BACKUPS = ROOT / "data" / "backups"  # data/ is in .gitignore
NOTE = "reset.json"  # what the backup folder remembers about Gmail and the files
SENDER_ADDRESS = parseaddr(SENDER)[1]
SUBJECTS = {email.subject for email in EMAILS}


def check_account(service, account: str) -> None:
    """Stop unless Gmail is signed in to the test inbox."""
    signed_in = service.users().getProfile(userId="me").execute()["emailAddress"]
    if signed_in.lower() != account.lower():
        raise SystemExit(
            f"Signed in as {signed_in}, not {account}, so nothing was changed. "
            "Delete token.json and sign in with the test inbox."
        )


def bot_label_ids(service) -> dict[str, str]:
    """The Gmail ID of each of the pipeline's labels, by name. Labels that don't exist yet are left out."""
    labels = service.users().labels().list(userId="me").execute().get("labels", [])
    names = set(LABELS.values())
    return {label["name"]: label["id"] for label in labels if label["name"] in names}


def find_test_emails(service) -> list[dict]:
    """The emails the seed script added: from its sender, with one of its subjects."""
    found, page = [], None
    while True:
        request = {"userId": "me", "q": f"from:{SENDER_ADDRESS}"}
        if page:
            request["pageToken"] = page
        response = service.users().messages().list(**request).execute()
        for item in response.get("messages", []):
            message = service.users().messages().get(
                userId="me", id=item["id"], format="metadata", metadataHeaders=["Subject"],
            ).execute()
            headers = message.get("payload", {}).get("headers", [])
            subject = next((h["value"] for h in headers if h["name"].lower() == "subject"), "")
            if subject in SUBJECTS:
                found.append({"id": message["id"], "subject": subject, "labelIds": message.get("labelIds", [])})
        page = response.get("nextPageToken")
        if not page:
            return found


def check_found(emails: list[dict]) -> None:
    """Stop unless every seeded email is there exactly once, so nothing else gets reset."""
    subjects = sorted(email["subject"] for email in emails)
    if subjects != sorted(SUBJECTS):
        raise SystemExit(
            f"Found {len(emails)} test emails, not the {len(EMAILS)} the seed script adds, "
            "so nothing was changed."
        )


def describe(emails: list[dict], label_ids: dict[str, str]) -> list[dict]:
    """Each test email's subject, read state and InvoiceBot labels, as the backup note stores them."""
    return [
        {
            "id": email["id"],
            "subject": email["subject"],
            "unread": "UNREAD" in email["labelIds"],
            "labels": sorted(name for name, label_id in label_ids.items() if label_id in email["labelIds"]),
        }
        for email in emails
    ]


def _show(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def plan(service, account: str, files: tuple[Path, ...] | None = None) -> None:
    """Show what a reset would change, without changing anything."""
    files = files or OUTPUT_FILES
    check_account(service, account)
    emails = find_test_emails(service)
    for email in describe(emails, bot_label_ids(service)):
        state = "unread" if email["unread"] else "read"
        print(f"{email['subject']} | {state} | {', '.join(email['labels']) or 'no InvoiceBot label'}")
    check_found(emails)
    for path in files:
        print(f"{'Back up and clear' if path.exists() else 'Not there, nothing to do'}: {_show(path)}")
    print(f"{len(emails)} emails would become unread with no InvoiceBot labels. "
          "This was a dry run, so nothing was changed.")


def reset(service, account: str, files: tuple[Path, ...] | None = None, backups: Path | None = None) -> Path:
    """Back up the results, clear them, and make every test email unread with no InvoiceBot label.

    Returns the backup folder, which --restore can put back.
    """
    files, backups = files or OUTPUT_FILES, backups or BACKUPS
    check_account(service, account)
    label_ids = bot_label_ids(service)
    emails = find_test_emails(service)
    check_found(emails)

    folder = backups / f"reset-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}"
    folder.mkdir(parents=True)
    # Clear the files before touching Gmail. If Gmail fails later, the emails keep their labels,
    # so the next run reads nothing, and --restore can put the files back.
    moved = []
    for path in (path for path in files if path.exists()):
        try:
            shutil.move(path, folder / path.name)
        except OSError as error:  # Windows won't move a file that's open in Excel
            for done in moved:
                shutil.move(folder / done.name, done)
            shutil.rmtree(folder)
            raise SystemExit(
                f"Couldn't move {_show(path)}, so nothing was changed. "
                "If it's open in Excel, close it and run the reset again."
            ) from error
        moved.append(path)
    note = {"account": account, "files": [path.name for path in moved], "emails": describe(emails, label_ids)}
    (folder / NOTE).write_text(json.dumps(note, indent=2), encoding="utf-8")
    service.users().messages().batchModify(
        userId="me",
        body={"ids": [email["id"] for email in emails], "addLabelIds": ["UNREAD"],
              "removeLabelIds": list(label_ids.values())},
    ).execute()
    return folder


def restore(service, account: str, folder: Path, files: tuple[Path, ...] | None = None) -> int:
    """Put back the files and the Gmail labels a reset saved. Returns how many emails were put back."""
    files = files or OUTPUT_FILES
    note = json.loads((folder / NOTE).read_text(encoding="utf-8"))
    if note["account"].lower() != account.lower():
        raise SystemExit(f"That backup is from {note['account']}, not {account}, so nothing was changed.")
    check_account(service, account)
    label_ids = bot_label_ids(service)
    for path in files:
        if path.name in note["files"]:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(folder / path.name, path)
        elif path.exists():
            path.unlink()  # it didn't exist before the reset, so a later run made it
    for email in note["emails"]:
        add = [label_ids[name] for name in email["labels"] if name in label_ids]
        remove = [label_id for name, label_id in label_ids.items() if name not in email["labels"]]
        (add if email["unread"] else remove).append("UNREAD")
        service.users().messages().modify(
            userId="me", id=email["id"], body={"addLabelIds": add, "removeLabelIds": remove},
        ).execute()
    return len(note["emails"])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Put the test inbox back to before the full run.")
    parser.add_argument("--account", required=True,
                        help="The test inbox's address. Nothing changes if you're signed in as anyone else.")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--dry-run", action="store_true", help="Show what would change, without changing anything.")
    choice.add_argument("--restore", type=Path, metavar="BACKUP_FOLDER",
                        help="Put back the files and labels saved in this backup folder.")
    args = parser.parse_args(argv)
    service = GmailClient().authenticate()  # opens a browser to sign in the first time
    if args.dry_run:
        plan(service, args.account)
    elif args.restore:
        count = restore(service, args.account, args.restore)
        print(f"Put back the results and the labels on {count} emails from {_show(args.restore)}.")
    else:
        folder = reset(service, args.account)
        print(f"Reset {len(EMAILS)} test emails to unread with no InvoiceBot labels. "
              f"The old results are in {_show(folder)}.")
        print(f'To undo: python scripts/reset_test_inbox.py --account {args.account} --restore "{_show(folder)}"')


if __name__ == "__main__":
    main()
