
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from invoicebot.logger import setup_logger
from invoicebot.ai_extractor import extract_invoice_data
from invoicebot.pdf_reader import extract_text_from_pdf


SAMPLE_DIR = ROOT / "sample_data"
OUTPUT_DIR = ROOT / "data"
RESULTS_FILE = OUTPUT_DIR / "gemini_extraction_results.json"

SAMPLE_FILES = [
    "sample_01_invoice_layout_a.pdf",
    "sample_02_invoice_layout_b.pdf",
    "sample_03_invoice_layout_c.pdf",
    "sample_04_invoice_layout_d.pdf",
    "sample_05_multipage_24_lines.pdf",
    "sample_06_scanned_invoice.pdf",
    "sample_07_purchase_order.pdf",
    "sample_08_invoice_with_po_reference.pdf",
]

logger = setup_logger()


def combine_page_content(document: dict[str, Any]) -> str:
    """
    Combine extracted page text and tables into one string for Gemini.

    Page numbers are included to preserve the document structure
    and help Gemini understand multipage invoices.
    """

    parts = []

    for page in document["pages"]:
        parts.append(f"PAGE {page['page_number']}")
        parts.append(page.get("text", ""))

        for table in page.get("tables", []):
            for row in table:
                parts.append(
                    " | ".join(
                        str(cell) if cell is not None else ""
                        for cell in row
                    )
                )

    return "\n".join(parts)


def build_success_result(
    filename: str,
    extracted_document: Any,
    document: dict[str, Any],
) -> dict[str, Any]:
    """
    Build a consistent result entry for a successful extraction.

    Supports both Pydantic models and dictionaries.
    """

    if hasattr(extracted_document, "model_dump"):
        extracted_data = extracted_document.model_dump(mode="json")
    else:
        extracted_data = extracted_document

    if not isinstance(extracted_data, dict):
        raise TypeError("Extracted document must be a dictionary.")

    return {
        "filename": filename,
        "status": "success",
        "extraction_method": (
            "ocr" if document.get("ocr_pages_processed") else "text"
        ),
        "page_count": document.get("page_count"),
        "document_type": extracted_data.get("document_type"),
        "document_number": extracted_data.get("document_number"),
        "supplier_name": extracted_data.get("supplier_name"),
        "client_name": extracted_data.get("client_name"),
        "currency": extracted_data.get("currency"),
        "grand_total": extracted_data.get("grand_total"),
        "line_count": len(extracted_data.get("lines", [])),
        "confidence": extracted_data.get("confidence"),
        "extracted_data": extracted_data,
        "error": None,
    }


def build_failure_result(
    filename: str,
    error: str,
    document: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Build a consistent result entry for a failed extraction.
    """

    return {
        "filename": filename,
        "status": "failed",
        "extraction_method": (
            "ocr"
            if document and document.get("ocr_pages_processed")
            else "text"
        ),
        "page_count": document.get("page_count") if document else None,
        "document_type": None,
        "document_number": None,
        "supplier_name": None,
        "client_name": None,
        "currency": None,
        "grand_total": None,
        "line_count": 0,
        "confidence": None,
        "extracted_data": None,
        "error": error,
    }


def load_previous_results() -> dict[str, Any]:
    """
    Load previous results so successful samples are not processed again.

    Failed samples can be retried when the script runs again.
    """

    if not RESULTS_FILE.exists():
        return {}

    try:
        with RESULTS_FILE.open("r", encoding="utf-8") as file:
            results = json.load(file)

        if not isinstance(results, dict):
            logger.warning(
                "Previous results file has an unexpected format."
            )
            return {}

        return results

    except (json.JSONDecodeError, OSError) as exc:
        logger.warning(
            "Could not load previous results: %s",
            exc,
        )
        return {}


def save_results(results: dict[str, Any]) -> None:
    """
    Save results after each sample so progress is not lost.
    """

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    with RESULTS_FILE.open("w", encoding="utf-8") as file:
        json.dump(
            results,
            file,
            indent=4,
            ensure_ascii=False,
        )

    logger.info(
        "Saved extraction results to %s",
        RESULTS_FILE,
    )


def main() -> int:
    """
    Process sample PDFs and extract invoice information using Gemini.

    Gemini API retries are handled internally by extract_invoice_data().
    """

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    logger.info("Starting Gemini extraction test.")
    logger.info(
        "Number of sample PDFs: %d",
        len(SAMPLE_FILES),
    )

    results = load_previous_results()

    successful_count = sum(
        1
        for result in results.values()
        if isinstance(result, dict)
        and result.get("status") == "success"
    )

    logger.info(
        "Previously successful samples: %d",
        successful_count,
    )

    for filename in SAMPLE_FILES:
        previous_result = results.get(filename, {})

        # Skip samples that were successfully processed previously.
        if (
            isinstance(previous_result, dict)
            and previous_result.get("status") == "success"
        ):
            logger.info(
                "Skipping previously successful sample: %s",
                filename,
            )
            continue

        pdf_path = SAMPLE_DIR / filename

        logger.info(
            "Processing sample: %s",
            filename,
        )

        # Check that the sample PDF exists before processing it.
        if not pdf_path.is_file():
            error_message = f"PDF file not found: {pdf_path}"

            logger.error(error_message)

            results[filename] = build_failure_result(
                filename,
                error_message,
            )

            save_results(results)
            continue

        document = None

        # Step 1: Extract text and tables from the PDF.
        try:
            document = extract_text_from_pdf(
                pdf_path,
                use_ocr=(
                    filename == "sample_06_scanned_invoice.pdf"
                ),
            )

            combined_text = combine_page_content(document)

            if not combined_text.strip():
                raise ValueError(
                    f"No text could be extracted from {filename}"
                )

        except Exception as exc:
            logger.exception(
                "PDF text extraction failed for %s",
                filename,
            )

            results[filename] = build_failure_result(
                filename,
                str(exc),
                document,
            )

            save_results(results)
            continue

        # Step 2: Send the extracted document text to Gemini.
        # Retry handling happens inside extract_invoice_data().
        try:
            extracted_document = extract_invoice_data(
                combined_text,
                pdf_path=pdf_path,
                cache_dir=ROOT / "data" / "extraction_cache",
            )

            results[filename] = build_success_result(
                filename,
                extracted_document,
                document,
            )

            logger.info(
                "Successfully extracted sample: %s",
                filename,
            )

        except Exception as exc:
            # This catches the final exception after Gemini's
            # internal retry attempts have been exhausted,
            # or a permanent error that should not be retried.
            logger.exception(
                "Gemini extraction failed for %s",
                filename,
            )

            results[filename] = build_failure_result(
                filename,
                str(exc),
                document,
            )

        # Save progress after every sample, whether successful or failed.
        save_results(results)

    # Calculate final extraction statistics.
    successful_count = sum(
        1
        for result in results.values()
        if isinstance(result, dict)
        and result.get("status") == "success"
    )

    failed_count = sum(
        1
        for result in results.values()
        if isinstance(result, dict)
        and result.get("status") == "failed"
    )

    logger.info("Gemini extraction test completed.")
    logger.info(
        "Successful samples: %d",
        successful_count,
    )
    logger.info(
        "Failed samples: %d",
        failed_count,
    )
    logger.info(
        "Results saved to: %s",
        RESULTS_FILE,
    )

    return 0 if failed_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
