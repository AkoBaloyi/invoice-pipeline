
# IMPORTS
# Load the logging library and Gmail client being tested.
import logging
from pathlib import Path


from src.invoicebot.gmail_client import GmailClient


# LOGGING CONFIGURATION
# Display Gmail connection and operation messages in the terminal.
logging.basicConfig(level=logging.INFO)


# GMAIL CONNECTION TEST
# Check authentication, Gmail labels, unread email retrieval
# and PDF attachment detection.
def main():

    gmail = GmailClient()

   # CREATE DOWNLOAD FOLDER
   # Store downloaded test attachments in the project data folder.
    DOWNLOAD_DIR = (    
       Path(__file__).resolve().parents[1]
       / "data"
       / "gmail_test_downloads"    
    )
    print(f"\nDownload folder location: {DOWNLOAD_DIR}")

    # STEP 1: Authenticate with the Gmail test account.
    print("\nConnecting to Gmail...")
    gmail.authenticate()
    print("Gmail connection successful.")

    # STEP 2: Check whether the required Gmail labels exist.
    # Create any labels that are missing.
    print("\nChecking Gmail labels...")
    labels = gmail.get_or_create_labels()
    print(f"Labels available: {list(labels.keys())}")

    # STEP 3: Retrieve unread emails that match the configured query.
    print("\nRetrieving unread emails...")
    emails = gmail.get_unread_emails()

    print(f"\nFound {len(emails)} unread emails.\n")

    
    # STEP 4: Display emails, identify PDF attachments and download them.
    for email in emails:

        message_id = email["id"]
        subject = gmail.get_email_subject(email)

        attachments = gmail.find_pdf_attachments(
            email.get("payload", {})
        )

        print(f"Email ID: {message_id}")
        print(f"Subject: {subject}")
        print(f"PDF attachments found: {len(attachments)}")

        # Download each detected PDF attachment.
        for attachment in attachments:

            print(f"  Filename: {attachment['filename']}")
            print(f"  Part ID: {attachment['part_id']}")

            downloaded_file = gmail.download_attachment(
                message_id,
                attachment,
                DOWNLOAD_DIR
            )

            print(f"  Downloaded to: {downloaded_file}")
            print(f"  File exists: {downloaded_file.exists()}")

        print("-" * 50)



# RUN THE TEST
# Execute the test when this file is run directly.
if __name__ == "__main__":
    main()
