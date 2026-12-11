from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

from invoicebot.logger import setup_logger
from invoicebot.ai_extractor import extract_invoice_data
from invoicebot.pdf_reader import extract_text_from_pdf


# Project paths
ROOT = Path(__file__).resolve().parents[1]

SAMPLE_DIR = ROOT / "sample_data"
OUTPUT_DIR = ROOT / "data"

RESULTS_FILE = OUTPUT_DIR / "gemini_extraction_results.json"

# Retry configuration
MAX_ATTEMPTS = 3
RETRY_DELAYS = [10, 20]

# Synthetic PDF samples
SAMPLES = [
    "sample_01_invoice_layout_a.pdf",
    "sample_02_invoice_layout_b.pdf",
    "sample_03_invoice_layout_c.pdf",
    "sample_04_invoice_layout_d.pdf",
    "sample_05_multipage_24_lines.pdf",
    "sample_06_scanned_invoice.pdf",
    "sample_07_purchase_order.pdf",
    "sample_08_invoice_with_po_reference.pdf",
]


# Configure the central InvoiceBot logger.
# This writes logs to logs/pipeline.log and the terminal.
logger = setup_logger()


def combine_page_content(document: dict[str, Any]) -> str:
    """Combine extracted page text and tables into one prompt."""

    parts = []

    for page in document.get("pages", []):
        parts.append(f"PAGE {page.get('page_number', '')}")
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
    document: dict[str, Any],
    extraction_method: str,
    result,
) -> dict[str, Any]:
    """Convert a validated Pydantic extraction into JSON-safe output."""

    extracted_data = result.model_dump(mode="json")

    return {
        "file_name": filename,
        "status": "success",
        "extraction_method": extraction_method,
        "page_count": document.get("page_count"),
        "document_type": result.document_type,
        "document_number": result.document_number,
        "supplier_name": result.supplier_name,
        "client_name": result.client_name,
        "currency": result.currency,
        "grand_total": (
            str(result.grand_total)
            if result.grand_total is not None
            else None
        ),
        "line_count": len(result.lines),
        "confidence": result.confidence,
        "extracted_data": extracted_data,
        "error": None,
    }


def build_failure_result(
    filename: str,
    error: str,
    extraction_method: str | None = None,
    page_count: int | None = None,
) -> dict[str, Any]:
    """Create a result entry for a failed extraction."""

    return {
        "file_name": filename,
        "status": "failed",
        "extraction_method": extraction_method,
        "page_count": page_count,
        "document_type": None,
        "document_number": None,
        "supplier_name": None,
        "client_name": None,
        "currency": None,
        "grand_total": None,
        "line_count": None,
        "confidence": None,
        "extracted_data": None,
        "error": error,
    }


def is_retryable_error(error: Exception) -> bool:
    """Identify temporary Gemini availability errors."""

    message = str(error).lower()

    retryable_indicators = [
        "503",
        "unavailable",
        "high demand",
        "temporarily unavailable",
    ]

    return any(
        indicator in message
        for indicator in retryable_indicators
    )


def load_previous_results() -> dict[str, dict[str, Any]]:
    """Load previous results so successful extractions can be reused."""

    if not RESULTS_FILE.exists():
        return {}

    try:
        previous_results = json.loads(
            RESULTS_FILE.read_text(encoding="utf-8")
        )

        if not isinstance(previous_results, list):
            logger.warning(
                "Previous results file is not a list. "
                "Starting without previous results."
            )
            return {}

        results_by_filename = {}

        for entry in previous_results:
            if isinstance(entry, dict) and entry.get("file_name"):
                results_by_filename[entry["file_name"]] = entry

        return results_by_filename

    except (json.JSONDecodeError, OSError):
        logger.exception(
            "Could not load previous extraction results."
        )
        return {}


def save_results(
    results_by_filename: dict[str, dict[str, Any]],
) -> None:
    """Save results in the same order as the configured samples."""

    ordered_results = [
        results_by_filename[filename]
        for filename in SAMPLES
        if filename in results_by_filename
    ]

    RESULTS_FILE.write_text(
        json.dumps(
            ordered_results,
            indent=4,
            default=str,
        ),
        encoding="utf-8",
    )

    logger.info(
        "Saved extraction results to %s",
        RESULTS_FILE,
    )


def main() -> int:
    """Run extraction, preserving successes and retrying failures."""

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    logger.info("Starting Gemini invoice extraction test.")
    logger.info("Sample directory: %s", SAMPLE_DIR)
    logger.info("Results file: %s", RESULTS_FILE)

    results_by_filename = load_previous_results()

    successful = sum(
        1
        for entry in results_by_filename.values()
        if entry.get("status") == "success"
    )

    skipped = 0

    print("\nGEMINI INVOICE EXTRACTION TEST")
    print("=" * 65)

    for filename in SAMPLES:
        print(f"\nTesting: {filename}")

        logger.info("Processing sample: %s", filename)

        previous_result = results_by_filename.get(filename)

        # Reuse successful extractions instead of calling Gemini again.
        if (
            previous_result is not None
            and previous_result.get("status") == "success"
        ):
            print("SKIPPED: Successful result already exists.")

            logger.info(
                "Skipping %s because a successful result already exists.",
                filename,
            )

            skipped += 1
            continue

        pdf_path = SAMPLE_DIR / filename

        if not pdf_path.is_file():
            error_message = "PDF file not found."

            print(f"FAILED: {error_message}")

            logger.error(
                "PDF file not found: %s",
                pdf_path,
            )

            results_by_filename[filename] = build_failure_result(
                filename,
                error_message,
            )

            save_results(results_by_filename)
            continue

        use_ocr = filename == "sample_06_scanned_invoice.pdf"

        extraction_method = "OCR" if use_ocr else "pdfplumber"

        page_count = None

        # Extract PDF text once. Local PDF errors do not need Gemini retries.
        try:
            document = extract_text_from_pdf(
                pdf_path,
                use_ocr=use_ocr,
            )

            page_count = document.get("page_count")

            combined_text = combine_page_content(document)

            if not combined_text.strip():
                raise ValueError(
                    "No text could be extracted from the PDF."
                )

        except Exception as error:
            logger.exception(
                "PDF text extraction failed for %s",
                filename,
            )

            print(f"FAILED: {error}")

            results_by_filename[filename] = build_failure_result(
                filename,
                str(error),
                extraction_method,
                page_count,
            )

            save_results(results_by_filename)
            continue

        # Retry Gemini only for temporary availability errors.
        result = None
        last_error = None

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                print(
                    f"Gemini attempt {attempt}/{MAX_ATTEMPTS}..."
                )

                logger.info(
                    "Starting Gemini attempt %d/%d for %s.",
                    attempt,
                    MAX_ATTEMPTS,
                    filename,
                )

                result = extract_invoice_data(
                    text=combined_text,
                    pdf_path=pdf_path,
                )

                break

            except Exception as error:
                last_error = error

                logger.warning(
                    "Gemini attempt %s failed for %s: %s",
                    attempt,
                    filename,
                    error,
                )

                if not is_retryable_error(error):
                    print(
                        "Not retrying: this does not appear to be "
                        "a temporary availability error."
                    )
                    break

                if attempt < MAX_ATTEMPTS:
                    delay = RETRY_DELAYS[attempt - 1]

                    print(
                        f"Gemini is temporarily unavailable. "
                        f"Retrying in {delay} seconds..."
                    )

                    logger.info(
                        "Retrying %s in %d seconds.",
                        filename,
                        delay,
                    )

                    time.sleep(delay)

        if result is None:
            error_message = (
                str(last_error)
                if last_error is not None
                else "Extraction failed without a returned result."
            )

            print(f"FAILED: {error_message}")

            logger.error(
                "Extraction failed for %s: %s",
                filename,
                error_message,
            )

            results_by_filename[filename] = build_failure_result(
                filename,
                error_message,
                extraction_method,
                page_count,
            )

            save_results(results_by_filename)
            continue

        result_entry = build_success_result(
            filename,
            document,
            extraction_method,
            result,
        )

        results_by_filename[filename] = result_entry

        successful += 1

        print("SUCCESS")
        print(f"Document type: {result.document_type}")
        print(f"Document number: {result.document_number}")
        print(f"Supplier: {result.supplier_name}")
        print(f"Client: {result.client_name}")
        print(f"Grand total: {result.grand_total}")
        print(f"Line items: {len(result.lines)}")
        print(f"Confidence: {result.confidence}")

        logger.info(
            "Successfully processed %s. Document number: %s",
            filename,
            result.document_number,
        )

        # Save after each sample so progress is not lost.
        save_results(results_by_filename)

    print("\n" + "=" * 65)
    print("TEST SUMMARY")
    print("=" * 65)

    print(f"Total samples: {len(SAMPLES)}")
    print(f"Successful extractions: {successful}")
    print(f"Previously successful samples skipped: {skipped}")

    final_failed = sum(
        1
        for filename in SAMPLES
        if (
            filename in results_by_filename
            and results_by_filename[filename].get("status") == "failed"
        )
    )

    print(f"Failed extractions: {final_failed}")
    print(f"Results saved to: {RESULTS_FILE}")

    logger.info(
        "Extraction test finished. Total samples: %d, "
        "successful: %d, skipped: %d, failed: %d",
        len(SAMPLES),
        successful,
        skipped,
        final_failed,
    )

    print(f"Log file: {ROOT / 'logs' / 'pipeline.log'}")

    if final_failed:
        print(
            "\nSome extractions remain unsuccessful. "
            "Review their errors before comparing accuracy."
        )
        return 1

    print("\nAll sample documents were processed successfully.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
