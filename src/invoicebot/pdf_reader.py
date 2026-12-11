import logging
from pathlib import Path

import pdfplumber

from invoicebot.ocr import extract_text_with_ocr


logger = logging.getLogger(__name__)


def extract_text_from_pdf(
    pdf_path: str | Path,
    ocr_threshold: int = 50,
    use_ocr: bool = False,
) -> dict:
    """
    Extract text and tables from a PDF.

    Optionally use OCR on pages with fewer than ocr_threshold characters.

    Returns a dictionary containing page-level and combined extraction
    results.
    """
    path = Path(pdf_path)

    logger.info("Starting PDF extraction: %s", path.name)

    try:
        if not path.is_file():
            raise FileNotFoundError(f"PDF file not found: {path}")

        if ocr_threshold < 0:
            raise ValueError("OCR threshold cannot be negative.")

        extracted_pages = []

        # Extract text and tables from each PDF page.
        with pdfplumber.open(path) as pdf:
            page_count = len(pdf.pages)

            logger.info(
                "Opened PDF successfully: %s (%d pages)",
                path.name,
                page_count,
            )

            for page_number, page in enumerate(pdf.pages, start=1):
                text = (page.extract_text() or "").strip()
                tables = page.extract_tables() or []

                character_count = len(text)
                needs_ocr = character_count < ocr_threshold

                extracted_pages.append({
                    "page_number": page_number,
                    "text": text,
                    "character_count": character_count,
                    "tables": tables,
                    "needs_ocr": needs_ocr,
                    "ocr_attempted": False,
                    "extraction_method": (
                        "pdfplumber" if text else "none"
                    ),
                })

                logger.info(
                    "Extracted page %d/%d from %s: "
                    "%d characters, %d table(s)",
                    page_number,
                    page_count,
                    path.name,
                    character_count,
                    len(tables),
                )

        # Identify pages requiring OCR.
        pages_needing_ocr = [
            page["page_number"]
            for page in extracted_pages
            if page["needs_ocr"]
        ]

        if pages_needing_ocr:
            logger.info(
                "PDF %s has %d page(s) below the OCR threshold: %s",
                path.name,
                len(pages_needing_ocr),
                pages_needing_ocr,
            )

        # Run OCR only when explicitly enabled.
        if use_ocr and pages_needing_ocr:
            logger.info(
                "Starting OCR fallback for %s",
                path.name,
            )

            try:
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

                            logger.info(
                                "OCR successfully extracted page %d "
                                "of %s: %d characters",
                                page["page_number"],
                                path.name,
                                len(ocr_text),
                            )
                        else:
                            logger.warning(
                                "OCR returned no text for page %d of %s",
                                page["page_number"],
                                path.name,
                            )

            except Exception:
                logger.exception(
                    "OCR fallback failed for PDF: %s",
                    path.name,
                )
                raise

        elif pages_needing_ocr and not use_ocr:
            logger.info(
                "OCR fallback disabled for %s. "
                "Pages needing OCR: %s",
                path.name,
                pages_needing_ocr,
            )

        # Combine text from all pages.
        combined_text = "\n\n".join(
            page["text"] for page in extracted_pages
        )

        result = {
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

        logger.info(
            "PDF extraction completed successfully: %s. "
            "Pages: %d, characters: %d, OCR pages processed: %d",
            path.name,
            page_count,
            len(combined_text),
            len(result["ocr_pages_processed"]),
        )

        return result

    except Exception:
        logger.exception(
            "PDF extraction failed: %s",
            path.name,
        )
        raise
