"""Application entry point. Sprint 1 will add Gmail orchestration here."""
from invoicebot.logger import setup_logger


def main() -> None:
    logger = setup_logger()

    logger.info("InvoiceBot setup is ready.")


if __name__ == "__main__":
    main()