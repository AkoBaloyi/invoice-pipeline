"""Logging configuration belongs here."""

import logging
from pathlib import Path


# Locate the root directory of the InvoiceBot project.
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Create the logs directory and define the log file location.
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "pipeline.log"


def setup_logger() -> logging.Logger:
    """
    Configure logging for the entire InvoiceBot pipeline.

    Logs are written to pipeline.log and displayed in the terminal.
    Returns the main InvoiceBot logger.
    """

    # Create the logs directory if it does not already exist.
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # Get the main application logger.
    logger = logging.getLogger("invoicebot")

    # Set the minimum logging level.
    logger.setLevel(logging.INFO)

    # Prevent log messages from being duplicated by the root logger.
    logger.propagate = False

    # Avoid adding duplicate handlers if logging is configured again.
    if not logger.handlers:

        # Define the format of each log message.
        formatter = logging.Formatter(
            fmt="%(asctime)s %(levelname)s %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )

        # Save log messages to the pipeline log file.
        file_handler = logging.FileHandler(
            LOG_FILE,
            encoding="utf-8"
        )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(formatter)

        # Display log messages in the terminal.
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(formatter)

        # Attach both handlers to the application logger.
        logger.addHandler(file_handler)
        logger.addHandler(console_handler)

    return logger
