
import logging
import shutil
from pathlib import Path

import pytesseract
from pdf2image import convert_from_path


logger = logging.getLogger(__name__)

_tesseract_checked = False


def configure_tesseract() -> None:
    """Locate and configure Tesseract when OCR is first requested."""
    global _tesseract_checked

    if _tesseract_checked:
        return

    tesseract_path = shutil.which("tesseract")

    if tesseract_path is None:
        windows_tesseract = Path(
            r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        )

        if windows_tesseract.is_file():
            tesseract_path = str(windows_tesseract)

    if tesseract_path is None:
        logger.warning(
            "Tesseract executable was not found. "
            "Install Tesseract or configure its executable path "
            "before using OCR."
        )
        raise RuntimeError(
            "Tesseract is not installed or could not be located."
        )

    pytesseract.pytesseract.tesseract_cmd = tesseract_path
    _tesseract_checked = True

    logger.info(
        "Tesseract configured successfully: %s",
        tesseract_path,
    )


def extract_text_with_ocr(
    pdf_path: str | Path,
    page_numbers: list[int],
    dpi: int = 300,
    language: str = "eng",
) -> list[dict]:
    """
    Extract text from selected PDF pages using OCR.

    Page numbers are 1-based.
    """
    path = Path(pdf_path)

    logger.info(
        "Starting OCR for %s. Pages: %s, DPI: %d, language: %s",
        path.name,
        page_numbers,
        dpi,
        language,
    )

    if not path.is_file():
        raise FileNotFoundError(f"PDF file not found: {path}")

    if any(number < 1 for number in page_numbers):
        raise ValueError("Page numbers must be positive integers.")

    if dpi < 1:
        raise ValueError("DPI must be a positive integer.")

    if not page_numbers:
        logger.info("No pages supplied for OCR: %s", path.name)
        return []

    # Configure Tesseract only when OCR is actually needed.
    configure_tesseract()

    results = []

    for page_number in page_numbers:
        logger.info(
            "Converting page %d of %s to an image.",
            page_number,
            path.name,
        )

        images = convert_from_path(
            path,
            dpi=dpi,
            first_page=page_number,
            last_page=page_number,
        )

        if not images:
            raise ValueError(
                f"Could not convert PDF page {page_number} to an image."
            )

        logger.info(
            "Running Tesseract OCR on page %d of %s.",
            page_number,
            path.name,
        )

        text = pytesseract.image_to_string(
            images[0],
            lang=language,
        ).strip()

        results.append({
            "page_number": page_number,
            "text": text,
        })

        if text:
            logger.info(
                "OCR completed for page %d of %s. Extracted %d characters.",
                page_number,
                path.name,
                len(text),
            )
        else:
            logger.warning(
                "OCR completed but returned no text for page %d of %s.",
                page_number,
                path.name,
            )

    logger.info(
        "OCR completed successfully for %s. Processed %d page(s).",
        path.name,
        len(results),
    )

    return results
