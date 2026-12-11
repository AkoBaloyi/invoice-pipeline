import logging
import shutil
from pathlib import Path

import pytesseract
from pdf2image import convert_from_path


logger = logging.getLogger(__name__)


# Locate Tesseract, including its standard Windows installation location.
tesseract_path = shutil.which("tesseract")

if tesseract_path is None:
    windows_tesseract = Path(
        r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    )

    if windows_tesseract.is_file():
        tesseract_path = str(windows_tesseract)

if tesseract_path:
    pytesseract.pytesseract.tesseract_cmd = tesseract_path
    logger.info("Tesseract configured successfully: %s", tesseract_path)
else:
    logger.warning(
        "Tesseract executable was not found. "
        "OCR may fail unless Tesseract is installed and configured."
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

    Args:
        pdf_path: Path to the PDF document.
        page_numbers: Page numbers to process using OCR.
        dpi: Resolution used when converting PDF pages to images.
        language: Tesseract language code.

    Returns:
        A list containing each page number and its OCR text.
    """
    path = Path(pdf_path)

    logger.info(
        "Starting OCR for %s. Pages: %s, DPI: %d, language: %s",
        path.name,
        page_numbers,
        dpi,
        language,
    )

    try:
        if not path.is_file():
            raise FileNotFoundError(
                f"PDF file not found: {path}"
            )

        if any(number < 1 for number in page_numbers):
            raise ValueError(
                "Page numbers must be positive integers."
            )

        if dpi < 1:
            raise ValueError(
                "DPI must be a positive integer."
            )

        if not page_numbers:
            logger.info(
                "No pages supplied for OCR: %s",
                path.name,
            )
            return []

        results = []

        for page_number in page_numbers:
            logger.info(
                "Converting page %d of %s to an image.",
                page_number,
                path.name,
            )

            try:
                images = convert_from_path(
                    path,
                    dpi=dpi,
                    first_page=page_number,
                    last_page=page_number,
                )

                if not images:
                    raise ValueError(
                        f"Could not convert PDF page "
                        f"{page_number} to an image."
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
                        "OCR completed for page %d of %s. "
                        "Extracted %d characters.",
                        page_number,
                        path.name,
                        len(text),
                    )
                else:
                    logger.warning(
                        "OCR completed but returned no text "
                        "for page %d of %s.",
                        page_number,
                        path.name,
                    )

            except Exception:
                logger.exception(
                    "OCR failed for page %d of %s.",
                    page_number,
                    path.name,
                )
                raise

        logger.info(
            "OCR completed successfully for %s. "
            "Processed %d page(s).",
            path.name,
            len(results),
        )

        return results

    except Exception:
        logger.exception(
            "OCR extraction failed for PDF: %s",
            path.name,
        )
        raise
