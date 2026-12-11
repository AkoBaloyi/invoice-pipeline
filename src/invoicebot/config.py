"""Environment-based configuration belongs here."""

from pathlib import Path

# PROJECT PATHS
# Locate the project root so credential files can be found
# regardless of where the application is launched.
PROJECT_ROOT = Path(__file__).resolve().parents[2]

CREDENTIALS_FILE = PROJECT_ROOT / "credentials.json"
TOKEN_FILE = PROJECT_ROOT / "token.json"

#GMAIL AUTH SETTINGS - Request permission to read & modify emails,
# downloading attachments, applyining labels & marking emails as read. 

GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]
GMAIL_USER = "me"  # "me" tells the gmail API to use the Auth acc

# EMAIL SEARCH FILTER:
# Retrieve unread emails while excluding emails that already have
# one of the pipeline's outcome labels.

UNREAD_EMAIL_QUERY = (
    "is:unread "
    "-label:InvoiceBot/Processed "
    "-label:InvoiceBot/NoPDF "
    "-label:InvoiceBot/NeedsReview "
    "-label:InvoiceBot/Duplicate"
)

# GMAIL OUTCOME LABELS: These labels help identify the pipeline outcome of each email. 
LABELS = {
    "processed": "InvoiceBot/Processed",
    "duplicate": "InvoiceBot/Duplicate",
    "no_pdf": "InvoiceBot/NoPDF",
    "needs_review": "InvoiceBot/NeedsReview",
}

# PIPELINE SETTINGS
# Maximum number of unread emails processed in one run.
MAX_EMAILS_PER_RUN = 10