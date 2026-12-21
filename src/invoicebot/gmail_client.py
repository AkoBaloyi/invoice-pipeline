
# IMPORTS
# Load the libraries needed for Gmail authentication,
# email retrieval, attachment downloads and file handling.

import base64
import logging
from pathlib import Path


from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from .config import (
    CREDENTIALS_FILE,
    TOKEN_FILE,
    GMAIL_SCOPES,
    GMAIL_USER,
    UNREAD_EMAIL_QUERY,
    LABELS,
)

import httplib2

from googleapiclient.errors import HttpError

from tenacity import (
    retry,
    retry_if_exception,
    wait_exponential,
    stop_after_attempt,
    before_sleep_log,
)

# LOGGING SETUP:
# This record important events and errors during Gmail operations.
logger = logging.getLogger(__name__)



# Check whether a Gmail API error should be retried.
def is_retryable_gmail_error(error):

    # Handle errors returned by the Gmail API.
    if isinstance(error, HttpError):

        # Get the HTTP status code.
        status = error.resp.status

        # Retry temporary server errors and rate-limit responses.
        if status in (429, 500, 502, 503, 504):
            return True

        # Gmail sometimes uses HTTP 403 for rate-limit errors.
        if status == 403:

            # Start with the error message.
            error_message = str(error).lower()

            # Add the response content if it exists.
            response_content = getattr(error, "content", b"")

            if isinstance(response_content, bytes):
                error_message += response_content.decode(
                    "utf-8", errors="ignore"
                ).lower()
            else:
                error_message += str(response_content).lower()

            # Retry only recognised Gmail rate-limit errors.
            return any(
                reason in error_message
                for reason in (
                    "ratelimitexceeded",
                    "userratelimitexceeded",
                    "quotaexceeded",
                )
            )

        # Do not retry other permanent HTTP errors.
        return False

    # Handle temporary network and connection errors.
    return isinstance(
        error,
        (TimeoutError, ConnectionError, httplib2.HttpLib2Error),
    )

@retry(
    retry=retry_if_exception(is_retryable_gmail_error),
    wait=wait_exponential(multiplier=5, min=5, max=10),
    stop=stop_after_attempt(3),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def execute_gmail_request(request):
    """Execute a Gmail API request with temporary-error retries."""

    return request.execute()


class GmailClient:

    # INITIALISE GMAIL CLIENT
    # Prepare the Gmail service connection before any API operations.
    def __init__(self):
        self.service = None

    # GMAIL AUTHENTICATION
    # Authenticate the application using OAuth 2.0.
    # Reuse an existing token where possible, refresh expired credentials,
    # or request permission through a browser when necessary.
    
    def authenticate(self):

        credentials = None

        if TOKEN_FILE.exists():
            credentials = Credentials.from_authorized_user_file(
                str(TOKEN_FILE),
                GMAIL_SCOPES
         )

        if credentials and credentials.expired and credentials.refresh_token:
            try:
                credentials.refresh(Request())

            except Exception as error:
                logger.warning(
                    "Token refresh failed. Starting new authentication: %s",
                        error
                )
                credentials = None

        if not credentials or not credentials.valid:

            if not CREDENTIALS_FILE.exists():
                raise FileNotFoundError(
                 "credentials.json was not found in the project root."
                )

            flow = InstalledAppFlow.from_client_secrets_file(
                str(CREDENTIALS_FILE),
                GMAIL_SCOPES
        )

            credentials = flow.run_local_server(port=0)

        # Save the refreshed or newly authorised credentials.
        TOKEN_FILE.write_text(credentials.to_json())

        self.service = build(
            "gmail",
            "v1",
            credentials=credentials
    )

        logger.info("Gmail authentication successful.")

        return self.service




    # RETRIEVE UNREAD EMAILS
    # Search the inbox using the configured query and retrieve
    # the full details of each matching email.
    def get_unread_emails(self, max_results=50):

        if self.service is None:
            raise RuntimeError("Authenticate before retrieving emails.")

        request = self.service.users().messages().list(
            userId=GMAIL_USER,
            q=UNREAD_EMAIL_QUERY,
            maxResults=max_results
      )

        response = execute_gmail_request(request)

        messages = response.get("messages", [])

        email_details = []

        for message in messages:

            request = self.service.users().messages().get(
                userId=GMAIL_USER,
                id=message["id"],
                format="full"
          )

            details = execute_gmail_request(request)

            email_details.append(details)

        logger.info("Retrieved %d unread emails.", len(email_details)) # Records how many unread emails Gmail returned

        return email_details

    # FIND PDF ATTACHMENTS
    # Search through the email's MIME structure, including nested parts,
    # to identify PDF attachments and capture their identifying details.
    def find_pdf_attachments(self, payload):

        pdf_attachments = []

        def inspect_part(part):

            filename = part.get("filename", "")
            mime_type = part.get("mimeType", "")

            # Identify PDFs using the filename or MIME content type.
            if filename.lower().endswith(".pdf") or mime_type == "application/pdf":

                body = part.get("body", {})

                pdf_attachments.append({
                    "filename": filename or "attachment.pdf",
                    "part_id": part.get("partId"),
                    "attachment_id": body.get("attachmentId"),
                    "data": body.get("data"),
                })

            # Check nested MIME parts for additional attachments.
            for child in part.get("parts", []):
                inspect_part(child)

        inspect_part(payload)

        logger.info("Found %d PDF attachment(s).", len(pdf_attachments))

        return pdf_attachments

    # DOWNLOAD PDF ATTACHMENTS
    # Retrieve attachment data from Gmail when it is not included
    # directly in the email response, decode it and save it locally.
    def download_attachment(self, message_id, attachment, destination):

        attachment_data = attachment.get("data")

        if not attachment_data and attachment.get("attachment_id"):

            request = self.service.users().messages().attachments().get(
                userId=GMAIL_USER,
                messageId=message_id,
                id=attachment["attachment_id"]
            )

            response = execute_gmail_request(request)

            attachment_data = response.get("data")

        if not attachment_data:
            raise ValueError("Attachment does not contain downloadable data.")

        # Decode Gmail's Base64 URL-safe attachment data into file bytes.
        file_data = base64.urlsafe_b64decode(
            attachment_data.encode("UTF-8")
        )

        # Create the download folder if it does not already exist.
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)

        # Include the email and MIME part identifiers in the filename
        # to reduce the risk of different attachments overwriting each other.
        original_name = Path(attachment["filename"]).name
        part_id = attachment.get("part_id") or "attachment"

        safe_part_id = "".join(
            character if character.isalnum() else "_"
            for character in part_id
        )

        file_path = destination / f"{message_id}_{safe_part_id}_{original_name}"

        file_path.write_bytes(file_data)

        logger.info("Downloaded attachment: %s", file_path.name)

        return file_path

    # CREATE OR RETRIEVE GMAIL LABELS
    # Check which pipeline labels already exist and create
    # any missing labels to support email outcome tracking.
    def get_or_create_labels(self):

        if self.service is None:
            raise RuntimeError("Authenticate before creating labels.")

        request = self.service.users().labels().list(
            userId=GMAIL_USER
       )
        response = execute_gmail_request(request)

        # Store existing label names and their Gmail IDs for reuse.
        existing_labels = {
            label["name"]: label["id"]
            for label in response.get("labels", [])
        }

        label_ids = {}

        for key, label_name in LABELS.items():

            if label_name in existing_labels:
                label_ids[key] = existing_labels[label_name]
                logger.info("Using existing Gmail label: %s", label_name)
                continue

            # Create the label only when it does not already exist.
            request = self.service.users().labels().create(
                userId=GMAIL_USER,
                body={
                    "name": label_name,
                    "labelListVisibility": "labelShow",
                    "messageListVisibility": "show",
                }
            )

            created_label = execute_gmail_request(request)

            label_ids[key] = created_label["id"]

            logger.info("Created Gmail label: %s", label_name)

        return label_ids

    # APPLY EMAIL LABELS
    # Add the selected outcome label to an email.
    # Only remove the UNREAD status when the caller explicitly requests it.
    # The main pipeline must decide when an email is safe to mark as read.
    def apply_label(self, message_id, label_id, mark_as_read=False):

        request_body = {
            "addLabelIds": [label_id]
        }

        if mark_as_read:
            request_body["removeLabelIds"] = ["UNREAD"]

        request = self.service.users().messages().modify(
            userId=GMAIL_USER,
            id=message_id,
            body=request_body
        )

        execute_gmail_request(request)

        logger.info(
            "Applied Gmail label %s to message %s; marked_as_read=%s.",
            label_id,
            message_id,
            mark_as_read,
        )
        

    # EXTRACT EMAIL SUBJECT
    # Read the subject from the email headers for identification
    # and reporting. Return a default value if no subject exists.
    def get_email_subject(self, message):

        headers = message.get("payload", {}).get("headers", [])

        for header in headers:
            if header.get("name", "").lower() == "subject":
                return header.get("value", "")

        return "(No subject)"

