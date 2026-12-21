from unittest.mock import MagicMock

import pytest

from invoicebot import ai_extractor


class FakeGeminiError(Exception):
    """Simulate a Gemini API error with an HTTP status code."""

    def __init__(self, status_code):
        super().__init__(f"Gemini API error: {status_code}")
        self.code = status_code


@pytest.fixture
def fake_client(monkeypatch):
    """Create a mock Gemini client and disable retry waiting."""

    client = MagicMock()

    # Prevent tests from waiting 5 or 10 seconds between retries.
    monkeypatch.setattr(
        ai_extractor._generate_gemini_content.retry,
        "sleep",
        lambda _: None,
    )

    return client


def test_temporary_error_triggers_retry(fake_client):
    """A temporary 503 error should trigger another attempt."""

    fake_client.models.generate_content.side_effect = [
        FakeGeminiError(503),
        FakeGeminiError(503),
        "successful response",
    ]

    result = ai_extractor._generate_gemini_content(
        fake_client,
        model="test-model",
        contents="test invoice",
        config=None,
    )

    assert result == "successful response"
    assert fake_client.models.generate_content.call_count == 3


def test_permanent_error_is_not_retried(fake_client):
    """A permanent 400 error should be raised immediately."""

    fake_client.models.generate_content.side_effect = FakeGeminiError(400)

    with pytest.raises(FakeGeminiError):
        ai_extractor._generate_gemini_content(
            fake_client,
            model="test-model",
            contents="test invoice",
            config=None,
        )

    assert fake_client.models.generate_content.call_count == 1


def test_final_exception_after_three_failed_attempts(fake_client):
    """After three temporary failures, the final exception is raised."""

    fake_client.models.generate_content.side_effect = FakeGeminiError(503)

    with pytest.raises(FakeGeminiError):
        ai_extractor._generate_gemini_content(
            fake_client,
            model="test-model",
            contents="test invoice",
            config=None,
        )

    assert fake_client.models.generate_content.call_count == 3


def test_temporary_failure_followed_by_success(fake_client):
    """Extraction should succeed if a later retry works."""

    fake_client.models.generate_content.side_effect = [
        FakeGeminiError(503),
        "successful response",
    ]

    result = ai_extractor._generate_gemini_content(
        fake_client,
        model="test-model",
        contents="test invoice",
        config=None,
    )

    assert result == "successful response"
    assert fake_client.models.generate_content.call_count == 2
