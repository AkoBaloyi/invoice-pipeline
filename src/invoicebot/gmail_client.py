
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


# LOGGING SETUP:
# This record important events and errors during Gmail operations.
logger = logging.getLogger(__name__)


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

        response = self.service.users().messages().list(
            userId=GMAIL_USER,
            q=UNREAD_EMAIL_QUERY,
            maxResults=max_results
        ).execute()

        messages = response.get("messages", [])

        email_details = []

        for message in messages:

            details = self.service.users().messages().get(
                userId=GMAIL_USER,
                id=message["id"],
                format="full"
            ).execute()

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

            response = self.service.users().messages().attachments().get(
                userId=GMAIL_USER,
                messageId=message_id,
                id=attachment["attachment_id"]
            ).execute()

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

        response = self.service.users().labels().list(
            userId=GMAIL_USER
        ).execute()

        # Store existing label names and their Gmail IDs for reuse.
        existing_labels = {
            label["name"]: label["id"]
            for label in response.get("labels", [])
        }

        label_ids = {}

        for key, label_name in LABELS.items():

            if label_name in existing_labels:
                label_ids[key] = existing_labels[label_name]
                continue

            if label_name in existing_labels:
                label_ids[key] = existing_labels[label_name]
                logger.info("Using existing Gmail label: %s", label_name)
                continue

            # Create the label only when it does not already exist.
            created_label = self.service.users().labels().create(
                userId=GMAIL_USER,
                body={
                    "name": label_name,
                    "labelListVisibility": "labelShow",
                    "messageListVisibility": "show",
                }
            ).execute()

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

        self.service.users().messages().modify(
            userId=GMAIL_USER,
            id=message_id,
            body=request_body
        ).execute()

        logger.info("Applied Gmail label successfully.")
        

    # EXTRACT EMAIL SUBJECT
    # Read the subject from the email headers for identification
    # and reporting. Return a default value if no subject exists.
    def get_email_subject(self, message):

        headers = message.get("payload", {}).get("headers", [])

        for header in headers:
            if header.get("name", "").lower() == "subject":
                return header.get("value", "")

        return "(No subject)"

