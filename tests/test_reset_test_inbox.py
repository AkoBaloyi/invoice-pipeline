"""Tests for scripts/reset_test_inbox.py, which puts the test inbox back to before the full run."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("reset_test_inbox", ROOT / "scripts" / "reset_test_inbox.py")
reset_test_inbox = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = reset_test_inbox
SPEC.loader.exec_module(reset_test_inbox)

ACCOUNT = "test-inbox@example.com"
LABEL_IDS = {"InvoiceBot/Processed": "Label_1", "InvoiceBot/Duplicate": "Label_2",
             "InvoiceBot/NeedsReview": "Label_3", "InvoiceBot/NoPDF": "Label_4"}
BOT_LABELS = set(LABEL_IDS.values())
# How the full run left each test email: its label, and whether it was marked read.
AFTER_THE_RUN = {
    "Invoice, layout A (sample 1)": "InvoiceBot/Duplicate",
    "Question about next week's deliveries": "InvoiceBot/NoPDF",
    "Invoice with a wrong total (sample 14)": "InvoiceBot/NeedsReview",
}
STAYS_UNREAD = {"InvoiceBot/NoPDF", "InvoiceBot/NeedsReview"}


class FakeRequest:
    def __init__(self, result: dict) -> None:
        self.result = result

    def execute(self) -> dict:
        return self.result


class FakeLabels:
    def list(self, userId):
        return FakeRequest({"labels": [{"name": "INBOX", "id": "INBOX"}]
                            + [{"name": name, "id": label_id} for name, label_id in LABEL_IDS.items()]})


class FakeMessages:
    """Gmail's messages, a few to a page, as the reset script asks for them."""

    page_size = 7

    def __init__(self, store: dict) -> None:
        self.store = store
        self.changes = []

    def list(self, userId, q, pageToken=None):
        sender = q.removeprefix("from:")
        ids = [key for key, message in self.store.items() if message["from"] == sender]
        start = int(pageToken or 0)
        result = {"messages": [{"id": key} for key in ids[start:start + self.page_size]]}
        if start + self.page_size < len(ids):
            result["nextPageToken"] = str(start + self.page_size)
        return FakeRequest(result)

    def get(self, userId, id, format, metadataHeaders):
        message = self.store[id]
        return FakeRequest({"id": id, "labelIds": sorted(message["labels"]),
                            "payload": {"headers": [{"name": "Subject", "value": message["subject"]}]}})

    def _change(self, ids, body) -> None:
        self.changes.append((list(ids), body))
        for key in ids:
            labels = self.store[key]["labels"]
            labels -= set(body.get("removeLabelIds", []))
            labels |= set(body.get("addLabelIds", []))

    def batchModify(self, userId, body):
        self._change(body["ids"], body)
        return FakeRequest({})

    def modify(self, userId, id, body):
        self._change([id], body)
        return FakeRequest({})


class FakeGmail:
    def __init__(self, store: dict, signed_in: str = ACCOUNT) -> None:
        self.signed_in = signed_in
        self.fake_messages = FakeMessages(store)

    def users(self):
        return self

    def getProfile(self, userId):
        return FakeRequest({"emailAddress": self.signed_in})

    def labels(self):
        return FakeLabels()

    def messages(self):
        return self.fake_messages


def after_the_run() -> dict:
    """The 18 seeded emails as the full run left them, plus two that aren't the reset's business."""
    store = {}
    for place, email in enumerate(reset_test_inbox.EMAILS):
        label = AFTER_THE_RUN.get(email.subject, "InvoiceBot/Processed")
        labels = {"INBOX", LABEL_IDS[label]} | ({"UNREAD"} if label in STAYS_UNREAD else set())
        store[f"seeded-{place}"] = {"from": reset_test_inbox.SENDER_ADDRESS, "subject": email.subject,
                                    "labels": labels}
    store["someone-else"] = {"from": "client@example.com", "subject": "Invoice, layout A (sample 1)",
                             "labels": {"INBOX", "Label_1"}}
    store["same-sender-other-subject"] = {"from": reset_test_inbox.SENDER_ADDRESS, "subject": "An older test",
                                          "labels": {"INBOX", "Label_2"}}
    return store


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, ...]:
    paths = (tmp_path / "output" / "invoice_lines.csv", tmp_path / "output" / "duplicates_log.csv",
             tmp_path / "output" / "review_queue.csv", tmp_path / "data" / "state" / "processed_registry.csv")
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"what the full run wrote to {path.name}\n", encoding="utf-8")
    return paths


def test_reset_moves_the_results_into_a_backup(files, tmp_path: Path) -> None:
    folder = reset_test_inbox.reset(FakeGmail(after_the_run()), ACCOUNT, files, tmp_path / "backups")

    assert not any(path.exists() for path in files)
    for path in files:
        assert (folder / path.name).read_text(encoding="utf-8") == f"what the full run wrote to {path.name}\n"
    note = json.loads((folder / reset_test_inbox.NOTE).read_text(encoding="utf-8"))
    assert note["files"] == [path.name for path in files]
    assert len(note["emails"]) == 18


def test_reset_makes_every_test_email_unread_with_no_bot_labels(files, tmp_path: Path) -> None:
    store = after_the_run()

    reset_test_inbox.reset(FakeGmail(store), ACCOUNT, files, tmp_path / "backups")

    seeded = [message for key, message in store.items() if key.startswith("seeded-")]
    assert all(message["labels"] == {"INBOX", "UNREAD"} for message in seeded)


def test_emails_the_seed_script_did_not_add_are_left_alone(files, tmp_path: Path) -> None:
    store = after_the_run()

    reset_test_inbox.reset(FakeGmail(store), ACCOUNT, files, tmp_path / "backups")

    assert store["someone-else"]["labels"] == {"INBOX", "Label_1"}
    assert store["same-sender-other-subject"]["labels"] == {"INBOX", "Label_2"}


def test_the_wrong_account_changes_nothing(files, tmp_path: Path) -> None:
    gmail = FakeGmail(after_the_run(), signed_in="someone.else@gmail.com")

    with pytest.raises(SystemExit, match="nothing was changed"):
        reset_test_inbox.reset(gmail, ACCOUNT, files, tmp_path / "backups")

    assert all(path.exists() for path in files)
    assert gmail.fake_messages.changes == []


@pytest.mark.parametrize("problem", ["one is missing", "one is there twice"])
def test_anything_but_the_18_test_emails_changes_nothing(problem, files, tmp_path: Path) -> None:
    store = after_the_run()
    if problem == "one is missing":
        del store["seeded-3"]
    else:
        store["seeded-again"] = dict(store["seeded-3"], labels={"INBOX", "UNREAD"})
    gmail = FakeGmail(store)

    with pytest.raises(SystemExit, match="nothing was changed"):
        reset_test_inbox.reset(gmail, ACCOUNT, files, tmp_path / "backups")

    assert all(path.exists() for path in files)
    assert gmail.fake_messages.changes == []
    assert not (tmp_path / "backups").exists()


def test_a_dry_run_changes_nothing(files, capsys: pytest.CaptureFixture) -> None:
    gmail = FakeGmail(after_the_run())

    reset_test_inbox.plan(gmail, ACCOUNT, files)

    assert all(path.exists() for path in files)
    assert gmail.fake_messages.changes == []
    out = capsys.readouterr().out
    assert "Invoice with a wrong total (sample 14) | unread | InvoiceBot/NeedsReview" in out
    assert "18 emails would become unread" in out and "nothing was changed" in out


def test_restore_puts_back_the_files_and_every_label(files, tmp_path: Path) -> None:
    store = after_the_run()
    before = {key: set(message["labels"]) for key, message in store.items()}
    gmail = FakeGmail(store)
    folder = reset_test_inbox.reset(gmail, ACCOUNT, files, tmp_path / "backups")
    for path in files:  # the live run writes new results
        path.write_text("what the live run wrote\n", encoding="utf-8")

    assert reset_test_inbox.restore(gmail, ACCOUNT, folder, files) == 18

    assert {key: message["labels"] for key, message in store.items()} == before
    for path in files:
        assert path.read_text(encoding="utf-8") == f"what the full run wrote to {path.name}\n"


def test_restore_removes_a_file_that_was_not_there_before_the_reset(files, tmp_path: Path) -> None:
    review_queue = files[2]
    review_queue.unlink()
    gmail = FakeGmail(after_the_run())
    folder = reset_test_inbox.reset(gmail, ACCOUNT, files, tmp_path / "backups")
    review_queue.write_text("what the live run wrote\n", encoding="utf-8")

    reset_test_inbox.restore(gmail, ACCOUNT, folder, files)

    assert not review_queue.exists()


def test_a_file_open_in_excel_puts_everything_back(files, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    move = reset_test_inbox.shutil.move
    review_queue = files[2]

    def move_unless_open(source, destination):
        if Path(source) == review_queue:
            raise PermissionError(32, "The process cannot access the file because it is being used", str(source))
        return move(source, destination)

    monkeypatch.setattr(reset_test_inbox.shutil, "move", move_unless_open)
    gmail = FakeGmail(after_the_run())

    with pytest.raises(SystemExit, match="review_queue.csv, so nothing was changed"):
        reset_test_inbox.reset(gmail, ACCOUNT, files, tmp_path / "backups")

    for path in files:  # the two files moved before it are back where they were
        assert path.read_text(encoding="utf-8") == f"what the full run wrote to {path.name}\n"
    assert gmail.fake_messages.changes == []
    assert list((tmp_path / "backups").iterdir()) == []


def test_a_backup_from_another_account_is_refused(files, tmp_path: Path) -> None:
    gmail = FakeGmail(after_the_run())
    folder = reset_test_inbox.reset(gmail, ACCOUNT, files, tmp_path / "backups")
    changes = len(gmail.fake_messages.changes)

    with pytest.raises(SystemExit, match="nothing was changed"):
        reset_test_inbox.restore(FakeGmail(after_the_run(), "other@example.com"), "other@example.com", folder, files)

    assert len(gmail.fake_messages.changes) == changes
