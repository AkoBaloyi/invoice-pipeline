
from pathlib import Path

import pdfplumber

from invoicebot.ocr import extract_text_with_ocr


def extract_text_from_pdf(
    pdf_path: str | Path,
    ocr_threshold: int = 50,
    use_ocr: bool = False,
) -> dict:
    """
    Extract text and tables from a PDF.
    Optionally use OCR on pages with fewer than ocr_threshold characters.
    """
    path = Path(pdf_path)

    if not path.is_file():
        raise FileNotFoundError(f"PDF file not found: {path}")

    if ocr_threshold < 0:
        raise ValueError("OCR threshold cannot be negative.")

    extracted_pages = []

    with pdfplumber.open(path) as pdf:
        page_count = len(pdf.pages)

        for page_number, page in enumerate(pdf.pages, start=1):
            text = (page.extract_text() or "").strip()
            tables = page.extract_tables() or []

            extracted_pages.append({
                "page_number": page_number,
                "text": text,
                "character_count": len(text),
                "tables": tables,
                "needs_ocr": len(text) < ocr_threshold,
                "ocr_attempted": False,
                "extraction_method": "pdfplumber" if text else "none",
            })

    pages_needing_ocr = [
        page["page_number"]
        for page in extracted_pages
        if page["needs_ocr"]
    ]

    if use_ocr and pages_needing_ocr:
        ocr_results = extract_text_with_ocr(
            path,
            page_numbers=pages_needing_ocr,
        )

        ocr_by_page = {
            result["page_number"]: result["text"]
            for result in ocr_results
        }

        for page in extracted_pages:
            if page["page_number"] in ocr_by_page:
                ocr_text = ocr_by_page[page["page_number"]]
                page["ocr_attempted"] = True

                if ocr_text:
                    page["text"] = ocr_text
                    page["character_count"] = len(ocr_text)
                    page["extraction_method"] = "ocr"

    combined_text = "\n\n".join(
        page["text"] for page in extracted_pages
    )

    return {
        "file_name": path.name,
        "page_count": page_count,
        "character_count": len(combined_text),
        "pages": extracted_pages,
        "text": combined_text,
        "pages_needing_ocr": pages_needing_ocr,
        "ocr_pages_processed": [
            page["page_number"]
            for page in extracted_pages
            if page["ocr_attempted"]
        ],
    }

