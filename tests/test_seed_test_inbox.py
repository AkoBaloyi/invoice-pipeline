"""Tests for scripts/seed_test_inbox.py, which fills the test Gmail inbox for the full run."""

import importlib.util
import sys
from datetime import UTC, datetime
from email import message_from_bytes, policy
from pathlib import Path

import pytest

from invoicebot.config import UNREAD_EMAIL_QUERY

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("seed_test_inbox", ROOT / "scripts" / "seed_test_inbox.py")
seed_test_inbox = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = seed_test_inbox  # dataclasses look the script up here while it loads
SPEC.loader.exec_module(seed_test_inbox)

ACCOUNT = "test-inbox@example.com"
START = datetime(2026, 12, 17, 8, 0, tzinfo=UTC)
SAMPLE_1 = "sample_01_invoice_layout_a.pdf"
TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "png": "image/png",
}


def names(message) -> list[str]:
    return [part.get_filename() for part in message.iter_attachments()]


def first_file(message) -> bytes:
    return next(message.iter_attachments()).get_content()


@pytest.fixture
def messages():
    return seed_test_inbox.build_messages(ACCOUNT, START)


class FakeRequest:
    def __init__(self, result: dict) -> None:
        self.result = result

    def execute(self) -> dict:
        return self.result


class FakeGmail:
    """Just enough of the Gmail API for seed(): who's signed in, what's unread, and what gets added.

    The method and argument names copy the Gmail API's own, like getProfile and userId.
    """

    def __init__(self, signed_in: str = ACCOUNT, unread: tuple[str, ...] = ()) -> None:
        self.signed_in = signed_in
        self.unread = [{"id": message_id} for message_id in unread]
        self.inserted = []
        self.query = None

    def users(self):
        return self

    def messages(self):
        return self

    def getProfile(self, userId):
        return FakeRequest({"emailAddress": self.signed_in})

    def list(self, userId, q):
        self.query = q
        return FakeRequest({"messages": self.unread} if self.unread else {})

    def insert(self, userId, body, media_body, internalDateSource):
        self.inserted.append((body, media_body, internalDateSource))
        return FakeRequest({"id": str(len(self.inserted))})


def test_every_sample_is_sent_once_plus_a_forwarded_copy_of_sample_1(messages) -> None:
    pdfs = sorted(name for message in messages for name in names(message) if name.endswith(".pdf"))
    samples = [path.name for path in (ROOT / "sample_data").glob("*.pdf")]

    assert pdfs == sorted([*samples, SAMPLE_1])


def test_the_brief_mix_of_emails_is_there(messages) -> None:
    attached = [names(message) for message in messages]

    assert [] in attached  # an email with no attachment
    assert ["signed_contract.docx"] in attached  # only a Word file
    assert ["delivery_photo.png"] in attached  # only a picture
    assert any(len(files) == 2 and all(f.endswith(".pdf") for f in files) for files in attached)


def test_every_original_arrives_before_its_copies(messages) -> None:
    dates = [message["Date"].datetime for message in messages]
    assert dates == sorted(set(dates))  # oldest first, a minute apart

    original, forward = [place for place, message in enumerate(messages) if names(message) == [SAMPLE_1]]
    copies = [place for place, message in enumerate(messages) if any("duplicate_of_01" in n for n in names(message))]
    assert original < min(copies) and forward > max(copies)


def test_the_forwarded_copy_has_the_same_bytes_as_sample_1(messages) -> None:
    original, forward = [message for message in messages if names(message) == [SAMPLE_1]]

    assert forward["Subject"].startswith("Fwd:")
    assert first_file(forward) == first_file(original) == (ROOT / "sample_data" / SAMPLE_1).read_bytes()


def test_attachments_keep_their_type_and_bytes_as_gmail_stores_them(messages) -> None:
    for message in messages:
        stored = message_from_bytes(message.as_bytes(policy=policy.SMTP), policy=policy.default)
        for before, after in zip(message.iter_attachments(), stored.iter_attachments(), strict=True):
            assert after.get_content_type() == TYPES[after.get_filename().rsplit(".", 1)[1]]
            assert after.get_content() == before.get_content()


def test_seed_adds_every_email_unread_to_the_inbox() -> None:
    gmail = FakeGmail()

    assert seed_test_inbox.seed(gmail, ACCOUNT) == len(seed_test_inbox.EMAILS) == 18

    assert all(body == {"labelIds": ["INBOX", "UNREAD"]} for body, _, _ in gmail.inserted)
    assert all(source == "dateHeader" for _, _, source in gmail.inserted)  # Gmail keeps the Date order
    upload = gmail.inserted[0][1]
    assert b"Subject: Invoice, layout A (sample 1)" in upload.getbytes(0, upload.size())


def test_the_wrong_account_gets_nothing() -> None:
    gmail = FakeGmail(signed_in="someone.else@gmail.com")

    with pytest.raises(SystemExit, match="nothing was added"):
        seed_test_inbox.seed(gmail, ACCOUNT)

    assert gmail.inserted == []


def test_an_inbox_with_unread_emails_gets_nothing() -> None:
    gmail = FakeGmail(unread=("old-email",))

    with pytest.raises(SystemExit, match="nothing was added"):
        seed_test_inbox.seed(gmail, ACCOUNT)

    assert gmail.inserted == []
    assert gmail.query == UNREAD_EMAIL_QUERY  # the same emails the pipeline would read


def test_allow_existing_adds_them_anyway() -> None:
    assert seed_test_inbox.seed(FakeGmail(unread=("old-email",)), ACCOUNT, allow_existing=True) == 18


def test_a_dry_run_never_signs_in(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    def no_gmail():
        raise AssertionError("a dry run must not sign in to Gmail")

    monkeypatch.setattr(seed_test_inbox, "GmailClient", no_gmail)

    seed_test_inbox.main(["--account", ACCOUNT, "--dry-run"])

    assert "18 emails for test-inbox@example.com" in capsys.readouterr().out
