
# IMPORTS
# Load tools for creating mock Gmail requests and simulating errors.
from unittest.mock import Mock, patch

# Import the Google API error class used to simulate permanent errors.
from googleapiclient.errors import HttpError

# Import the Gmail retry function being tested.
from invoicebot.gmail_client import execute_gmail_request


# TEST 1: RETRY A TEMPORARY GMAIL ERROR
# Confirm that a temporary network error is retried and eventually succeeds.
def test_gmail_request_retries_temporary_error():

    # Create a mock request so no real Gmail API call is made.
    request = Mock()

    # Simulate two temporary failures followed by a successful response.
    request.execute.side_effect = [
        TimeoutError("Temporary network issue"),
        TimeoutError("Temporary network issue"),
        {"messages": []},
    ]

    # Disable the actual waiting time so the test runs quickly.
    with patch.object(execute_gmail_request.retry, "sleep"):

        # Execute the request using the Gmail retry function.
        result = execute_gmail_request(request)

    # Confirm that the final response was returned successfully.
    assert result == {"messages": []}

    # Confirm that the request was attempted three times.
    assert request.execute.call_count == 3


# TEST 2: DO NOT RETRY A PERMANENT GMAIL ERROR
# Confirm that a permanent API error is raised without retrying.
def test_gmail_request_does_not_retry_permanent_error():

    # Create a mock Gmail request.
    request = Mock()

    # Simulate an HTTP 400 error (a permanent bad-request error).
    error = HttpError(
        resp=Mock(status=400),
        content=b"Invalid request",
    )

    # Configure the request to raise the simulated error.
    request.execute.side_effect = error

    # Confirm that the error is raised and not retried.
    try:
        execute_gmail_request(request)
        assert False, "Expected HttpError"
    except HttpError:
        pass

    # Confirm that the request was attempted only once.
    assert request.execute.call_count == 1


# TEST 3: STOP AFTER THREE FAILED ATTEMPTS
# Confirm that repeated temporary failures do not cause endless retries.
def test_gmail_request_stops_after_three_attempts():

    # Create a mock request.
    request = Mock()

    # Simulate a network error on every attempt.
    request.execute.side_effect = TimeoutError("Network unavailable")

    # Disable actual waiting time between retry attempts.
    with patch.object(execute_gmail_request.retry, "sleep"):

        # Confirm that the final network error is raised.
        try:
            execute_gmail_request(request)
            assert False, "Expected TimeoutError"
        except TimeoutError:
            pass

    # Confirm that the retry limit of three attempts was respected.
    assert request.execute.call_count == 3


# TEST 4: RETRY AN HTTP 503 ERROR
# Confirm that a temporary Gmail service-unavailable error is retried.

def test_gmail_request_retries_http_503():

    # Create a mock Gmail request.
    request = Mock()

    # Simulate an HTTP 503 Service Unavailable error.
    error = HttpError(
        resp=Mock(status=503),
        content=b"Service unavailable",
    )

    # First attempt fails with HTTP 503.
    # Second attempt succeeds.
    request.execute.side_effect = [
        error,
        {"messages": []},
    ]

    # Disable actual waiting time between retry attempts.
    with patch.object(execute_gmail_request.retry, "sleep"):

        # Execute the Gmail request.
        result = execute_gmail_request(request)

    # Confirm that the successful response was returned.
    assert result == {"messages": []}

    # Confirm that the request was attempted twice.
    assert request.execute.call_count == 2


# TEST 5: RETRY A 403 RATE-LIMIT ERROR
# Confirm that Gmail rate-limit errors are retried.


def test_gmail_request_retries_403_rate_limit():

    # Create a mock Gmail request.
    request = Mock()

   # Simulate a Gmail HTTP 403 user rate-limit error.
    error = HttpError(
    resp=Mock(status=403, reason="Forbidden"),
    content=b'{"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}',
)

   # Make the rate-limit reason available to the retry checker.
    error._retry_reason = "userRateLimitExceeded"

    # First attempt fails because of rate limiting.
    # Second attempt succeeds.
    request.execute.side_effect = [
        error,
        {"messages": []},
    ]

    # Disable actual waiting time between retry attempts.
    with patch.object(execute_gmail_request.retry, "sleep"):

        # Execute the Gmail request.
        result = execute_gmail_request(request)

    # Confirm that the successful response was returned.
    assert result == {"messages": []}

    # Confirm that the request was attempted twice.
    assert request.execute.call_count == 2
