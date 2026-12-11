"""Checks that the validator, duplicate check and CSV writer write to Moji's pipeline log."""

import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from invoicebot import csv_writer, dedupe, validator
from invoicebot import logger as pipeline_logger
from invoicebot.models import ExtractedDocument, ExtractionMethod

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 7)
SAVED_AT = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def checked(changes: dict | None = None) -> ExtractedDocument:
    """The agreed good invoice, with any changes, checked by the model as the pipeline will."""
    data = json.loads((FIXTURES / "valid_invoice.json").read_text(encoding="utf-8"))
    return ExtractedDocument.model_validate_json(json.dumps(data | (changes or {})))


def entry_for(document: ExtractedDocument) -> dedupe.RegistryEntry:
    """What the pipeline knows about the document's email and file."""
    return dedupe.RegistryEntry("email-1", "1", "invoice.pdf", "a" * 64, dedupe.business_key(document), SAVED_AT)


@pytest.fixture
def pipeline_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Moji's real setup_logger(), writing to a temporary pipeline.log instead of logs/."""
    monkeypatch.setattr(pipeline_logger, "LOG_DIR", tmp_path)
    monkeypatch.setattr(pipeline_logger, "LOG_FILE", tmp_path / "pipeline.log")
    app_logger = logging.getLogger("invoicebot")
    before = (app_logger.level, app_logger.propagate, app_logger.handlers[:])
    app_logger.handlers.clear()  # setup_logger() only adds its handlers if there are none
    pipeline_logger.setup_logger()
    yield tmp_path / "pipeline.log"
    for handler in app_logger.handlers:  # put everything back, so other tests aren't affected
        handler.close()
    app_logger.handlers[:] = before[2]
    app_logger.setLevel(before[0])
    app_logger.propagate = before[1]


@pytest.mark.parametrize("module", [validator, dedupe, csv_writer], ids=["validator", "dedupe", "csv_writer"])
def test_each_module_logs_through_the_invoicebot_logger(module) -> None:
    # Named after the module, e.g. "invoicebot.validator", so its messages reach Moji's "invoicebot" logger.
    assert module.logger.name == module.__name__
    assert module.logger.handlers == []  # no setup of its own, so nothing is written twice
    assert module.logger.propagate


def test_a_run_writes_every_step_to_the_pipeline_log(pipeline_log: Path, tmp_path: Path) -> None:
    document = checked()
    entry = entry_for(document)
    validator.reasons_for_review(document, TODAY)
    registry = dedupe.Registry(tmp_path / "processed_registry.csv")
    rows = csv_writer.build_rows(document, entry, ExtractionMethod.TEXT)
    csv_writer.write_invoice_lines(rows, tmp_path / "invoice_lines.csv")
    registry.add(entry)
    copy = registry.match_file("a" * 64)  # the same file again, like sample 9
    csv_writer.log_duplicate(copy, "email-9", "1", "copy.pdf", SAVED_AT, tmp_path / "duplicates_log.csv")
    csv_writer.queue_for_review(["NOT_AN_INVOICE"], "email-13", "1", "flyer.pdf", SAVED_AT,
                                path=tmp_path / "review_queue.csv")

    log = pipeline_log.read_text(encoding="utf-8")
    for line in [
        "INFO invoicebot.validator: INVOICE INV-2026-00418 passed every check.",
        "INFO invoicebot.dedupe: Registry loaded with 0 saved documents.",
        "INFO invoicebot.csv_writer: Added 2 of 2 rows to invoice_lines.csv.",
        "INFO invoicebot.dedupe: Registry now remembers invoice.pdf.",
        "INFO invoicebot.dedupe: Copy of invoice.pdf found by FILE_HASH.",
        "INFO invoicebot.csv_writer: Wrote copy.pdf to duplicates_log.csv, as a copy of invoice.pdf.",
        "INFO invoicebot.csv_writer: Wrote flyer.pdf to review_queue.csv: NOT_AN_INVOICE.",
    ]:
        assert line in log


def test_a_document_that_needs_review_is_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)

    validator.reasons_for_review(checked({"grand_total": 36310.00}), TODAY)  # a wrong total, like sample 14

    assert caplog.record_tuples == [
        ("invoicebot.validator", logging.WARNING, "INVOICE INV-2026-00418 needs review: TOTAL_MISMATCH"),
    ]


def test_a_second_run_logs_that_nothing_was_added(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    document = checked()
    rows = csv_writer.build_rows(document, entry_for(document), ExtractionMethod.TEXT)
    csv_writer.write_invoice_lines(rows, tmp_path / "invoice_lines.csv")
    caplog.set_level(logging.INFO)

    csv_writer.write_invoice_lines(rows, tmp_path / "invoice_lines.csv")

    assert caplog.messages == ["Added 0 of 2 rows to invoice_lines.csv."]


def test_a_file_with_other_columns_is_logged_as_an_error(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "invoice_lines.csv"
    path.write_text("record_id,supplier_name\n", encoding="utf-8")  # like a file from an older version
    document = checked()
    rows = csv_writer.build_rows(document, entry_for(document), ExtractionMethod.TEXT)
    caplog.set_level(logging.INFO)

    with pytest.raises(ValueError):
        csv_writer.write_invoice_lines(rows, path)

    assert caplog.record_tuples == [
        ("invoicebot.csv_writer", logging.ERROR, "invoice_lines.csv has different columns, so no rows were added to it."),
    ]
