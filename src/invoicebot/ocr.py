from pathlib import Path
import shutil

import pytesseract
from pdf2image import convert_from_path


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


def extract_text_with_ocr(
    pdf_path: str | Path,
    page_numbers: list[int],
    dpi: int = 300,
    language: str = "eng",
) -> list[dict]:
    """
    Extract text from selected PDF pages using OCR.

    Page numbers are 1-based.
    Returns a list containing each page number and its OCR text.
    """
    path = Path(pdf_path)

    if not path.is_file():
        raise FileNotFoundError(f"PDF file not found: {path}")

    if any(number < 1 for number in page_numbers):
        raise ValueError("Page numbers must be positive integers.")

    if dpi < 1:
        raise ValueError("DPI must be a positive integer.")

    results = []

    for page_number in page_numbers:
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

        text = pytesseract.image_to_string(
            images[0],
            lang=language,
        ).strip()

        results.append({
            "page_number": page_number,
            "text": text,
        })

    return results
