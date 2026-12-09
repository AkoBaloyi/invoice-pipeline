
import json
from pathlib import Path

from invoicebot.pdf_reader import extract_text_from_pdf
from invoicebot.ai_extractor import extract_invoice_data


SAMPLE_DIR = Path("sample_data")
OUTPUT_DIR = Path("data")
RESULTS_FILE = OUTPUT_DIR / "gemini_extraction_results.json"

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


def combine_page_content(document):
    """Combine extracted page text and tables into one prompt."""
    parts = []

    for page in document["pages"]:
        parts.append(f"PAGE {page['page_number']}")
        parts.append(page["text"])

        for table in page["tables"]:
            for row in table:
                parts.append(
                    " | ".join(
                        str(cell) if cell is not None else ""
                        for cell in row
                    )
                )

    return "\n".join(parts)


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    results = []

    print("\nGEMINI INVOICE EXTRACTION TEST")
    print("=" * 60)

    for filename in SAMPLES:
        pdf_path = SAMPLE_DIR / filename

        print(f"\nTesting: {filename}")

        if not pdf_path.exists():
            print("FAILED: PDF file not found.")
            continue

        # Sample 6 is the scanned invoice.
        use_ocr = filename == "sample_06_scanned_invoice.pdf"

        try:
            document = extract_text_from_pdf(
                pdf_path,
                use_ocr=use_ocr,
            )

            combined_text = combine_page_content(document)

            if not combined_text.strip():
                print("FAILED: No text could be extracted.")
                continue

            result = extract_invoice_data(
                text=combined_text,
                pdf_path=pdf_path,
            )

            results.append({
                "file_name": filename,
                "extraction_method": (
                    "OCR" if use_ocr else "pdfplumber"
                ),
                "page_count": document["page_count"],
                "document_type": result.get("document_type"),
                "document_number": result.get("document_number"),
                "supplier_name": result.get("supplier_name"),
                "client_name": result.get("client_name"),
                "currency": result.get("currency"),
                "grand_total": str(result.get("grand_total")),
                "line_count": len(result.get("lines", [])),
                "confidence": result.get("confidence"),
                "extracted_data": result,
            })

            print("SUCCESS")
            print(f"Document type: {result.get('document_type')}")
            print(f"Document number: {result.get('document_number')}")
            print(f"Supplier: {result.get('supplier_name')}")
            print(f"Client: {result.get('client_name')}")
            print(f"Grand total: {result.get('grand_total')}")
            print(f"Line items: {len(result.get('lines', []))}")
            print(f"Confidence: {result.get('confidence')}")

        except Exception as error:
            print(f"FAILED: {error}")

    RESULTS_FILE.write_text(
        json.dumps(results, indent=4, default=str),
        encoding="utf-8",
    )

    print("\n" + "=" * 60)
    print("TEST SUMMARY")
    print("=" * 60)
    print(f"Successful extractions: {len(results)}/{len(SAMPLES)}")
    print(f"Failed extractions: {len(SAMPLES) - len(results)}")
    print(f"Results saved to: {RESULTS_FILE}")


if __name__ == "__main__":
    main()
