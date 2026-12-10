
from __future__ import annotations

import csv
import json
import math
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]

RESULTS_FILE = ROOT / "data" / "gemini_extraction_results.json"

EXPECTED_FILE = (
    ROOT
    / "tests"
    / "expected_outputs"
    / "expected_outcomes_role_b.csv"
)

TOLERANCE = Decimal("0.01")


DOCUMENT_FIELDS = [
    "document_type",
    "document_number",
    "po_number",
    "document_date",
    "due_date",
    "supplier_name",
    "supplier_tax_id",
    "supplier_address",
    "client_name",
    "client_address",
    "currency",
    "subtotal",
    "tax_total",
    "grand_total",
    "shipment_ref",
]


LINE_FIELDS = [
    "line_number",
    "item_code",
    "description",
    "quantity",
    "unit_of_measure",
    "unit_price",
    "line_discount",
    "line_tax_rate",
    "line_total",
]


NUMERIC_FIELDS = {
    "subtotal",
    "tax_total",
    "grand_total",
    "line_number",
    "quantity",
    "unit_price",
    "line_discount",
    "line_tax_rate",
    "line_total",
}


def is_missing(value: Any) -> bool:
    """Return True for None, blank strings and NaN values."""

    if value is None:
        return True

    if isinstance(value, str):
        return value.strip() == ""

    if isinstance(value, float) and math.isnan(value):
        return True

    return False


def compare_values(
    expected: Any,
    actual: Any,
    field: str,
) -> bool:
    """Compare expected and extracted values."""

    if is_missing(expected):
        return is_missing(actual)

    if is_missing(actual):
        return False

    # Extract the actual field name from labels such as
    # "line 1: unit_price".
    field_name = field.rsplit(": ", 1)[-1]

    if field_name in NUMERIC_FIELDS:
        try:
            expected_number = Decimal(str(expected).strip())
            actual_number = Decimal(str(actual).strip())

            if (
                not expected_number.is_finite()
                or not actual_number.is_finite()
            ):
                return False

            return (
                abs(expected_number - actual_number)
                <= TOLERANCE
            )

        except (InvalidOperation, ValueError, TypeError):
            return False

    return (
        str(expected).strip().casefold()
        == str(actual).strip().casefold()
    )

def load_expected_data() -> dict[str, list[dict[str, str]]]:
    """Load expected CSV rows grouped by sample filename."""

    if not EXPECTED_FILE.is_file():
        raise FileNotFoundError(
            f"Expected outcomes file not found: {EXPECTED_FILE}"
        )

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)

    with EXPECTED_FILE.open(
        "r",
        newline="",
        encoding="utf-8-sig",
    ) as file:

        reader = csv.DictReader(file)

        if not reader.fieldnames:
            raise ValueError(
                "Expected outcomes CSV is empty."
            )

        required_columns = {
            "sample_file",
            *DOCUMENT_FIELDS,
            *LINE_FIELDS,
        }

        missing_columns = required_columns - set(reader.fieldnames)

        if missing_columns:
            raise ValueError(
                "Expected outcomes CSV is missing columns: "
                + ", ".join(sorted(missing_columns))
            )

        for row in reader:
            filename = (row.get("sample_file") or "").strip()

            if not filename:
                raise ValueError(
                    "An expected outcomes row has no sample_file."
                )

            grouped[filename].append(row)

    if not grouped:
        raise ValueError(
            "No expected documents were found in the CSV."
        )

    return dict(grouped)


def load_extraction_results() -> dict[str, dict[str, Any]]:
    """Load extraction results and index them by filename."""

    if not RESULTS_FILE.is_file():
        raise FileNotFoundError(
            f"Extraction results file not found: {RESULTS_FILE}"
        )

    try:
        results = json.loads(
            RESULTS_FILE.read_text(encoding="utf-8")
        )

    except json.JSONDecodeError as exc:
        raise ValueError(
            f"Could not parse extraction results JSON: {exc}"
        ) from exc

    if not isinstance(results, list):
        raise ValueError(
            "Extraction results must be a JSON list."
        )

    indexed: dict[str, dict[str, Any]] = {}

    for result in results:

        if not isinstance(result, dict):
            raise ValueError(
                "An extraction result is not a valid JSON object."
            )

        filename = result.get("file_name")

        if not filename:
            raise ValueError(
                "An extraction result has no file_name."
            )

        if filename in indexed:
            raise ValueError(
                f"Duplicate extraction result found for {filename}."
            )

        indexed[filename] = result

    return indexed


def record_failure(
    failures: list[tuple[str, str, Any, Any]],
    filename: str,
    field: str,
    expected: Any,
    actual: Any,
    totals: dict[str, int],
) -> None:
    """Record one failed comparison."""

    totals["checks"] += 1

    failures.append(
        (filename, field, expected, actual)
    )


def record_comparison(
    filename: str,
    field: str,
    expected: Any,
    actual: Any,
    failures: list[tuple[str, str, Any, Any]],
    totals: dict[str, int],
) -> None:
    """Compare one field and update the totals."""

    totals["checks"] += 1

    if compare_values(expected, actual, field):
        totals["passed"] += 1

    else:
        failures.append(
            (filename, field, expected, actual)
        )


def compare_document(
    filename: str,
    expected_rows: list[dict[str, str]],
    result: dict[str, Any],
    failures: list[tuple[str, str, Any, Any]],
    totals: dict[str, int],
) -> None:
    """Compare one successfully extracted document."""

    extracted = result.get("extracted_data")

    if not isinstance(extracted, dict):
        record_failure(
            failures,
            filename,
            "extracted_data",
            "Valid extracted document",
            extracted,
            totals,
        )
        return

    print(f"\nTesting: {filename}")

    # The document-level fields are repeated in the CSV
    # for every line item, so use the first row.
    expected_document = expected_rows[0]

    for field in DOCUMENT_FIELDS:

        if field not in extracted:
            record_failure(
                failures,
                filename,
                field,
                expected_document.get(field),
                "<FIELD MISSING>",
                totals,
            )
            continue

        record_comparison(
            filename,
            field,
            expected_document.get(field),
            extracted[field],
            failures,
            totals,
        )

    # Sort expected lines by their original line numbers.
    expected_lines = sorted(
        expected_rows,
        key=lambda row: (
            int(row["line_number"])
            if not is_missing(row.get("line_number"))
            else -1
        ),
    )

    actual_lines = extracted.get("lines")

    if not isinstance(actual_lines, list):
        record_failure(
            failures,
            filename,
            "lines",
            "List of line items",
            actual_lines,
            totals,
        )
        return

    print(
        f"Expected lines: {len(expected_lines)} | "
        f"Extracted lines: {len(actual_lines)}"
    )

    # Check total number of extracted line items.
    record_comparison(
        filename,
        "line_count",
        len(expected_lines),
        len(actual_lines),
        failures,
        totals,
    )

    # Index extracted lines by their line numbers.
    actual_by_number: dict[str, dict[str, Any]] = {}

    for index, line in enumerate(actual_lines):

        if not isinstance(line, dict):
            record_failure(
                failures,
                filename,
                f"line {index + 1}: structure",
                "Line item object",
                line,
                totals,
            )
            continue

        line_number = line.get("line_number")

        if is_missing(line_number):
            record_failure(
                failures,
                filename,
                f"line {index + 1}: line_number",
                "A line number",
                line_number,
                totals,
            )
            continue

        key = str(line_number).strip()

        if key in actual_by_number:
            record_failure(
                failures,
                filename,
                f"line {key}: duplicate line number",
                "Unique line number",
                key,
                totals,
            )
            continue

        actual_by_number[key] = line

    # Match each expected line with the extracted line
    # having the same line number.
    for expected_line in expected_lines:

        expected_number = str(
            expected_line.get("line_number", "")
        ).strip()

        actual_line = actual_by_number.get(expected_number)

        if actual_line is None:
            record_failure(
                failures,
                filename,
                f"line {expected_number}: missing line",
                "Expected line item",
                "<NOT EXTRACTED>",
                totals,
            )
            continue

        for field in LINE_FIELDS:

            if field not in actual_line:
                record_failure(
                    failures,
                    filename,
                    f"line {expected_number}: {field}",
                    expected_line.get(field),
                    "<FIELD MISSING>",
                    totals,
                )
                continue

            record_comparison(
                filename,
                f"line {expected_number}: {field}",
                expected_line.get(field),
                actual_line[field],
                failures,
                totals,
            )

    # Detect unexpected extra line numbers.
    expected_numbers = {
        str(row.get("line_number", "")).strip()
        for row in expected_lines
    }

    for actual_number in actual_by_number:

        if actual_number not in expected_numbers:
            record_failure(
                failures,
                filename,
                f"line {actual_number}: unexpected line",
                "<NO EXTRA LINE EXPECTED>",
                actual_number,
                totals,
            )


def main() -> int:
    """Run the full extraction accuracy comparison."""

    expected_documents = load_expected_data()
    extraction_results = load_extraction_results()

    failures: list[tuple[str, str, Any, Any]] = []

    totals = {
        "checks": 0,
        "passed": 0,
    }

    print("\nEXTRACTION ACCURACY REPORT")
    print("=" * 70)

    # Every expected document must have a result.
    for filename, expected_rows in expected_documents.items():

        result = extraction_results.get(filename)

        if result is None:
            print(
                f"\nFAILED: {filename} has no extraction result."
            )

            record_failure(
                failures,
                filename,
                "document extraction",
                "Successful extraction",
                "<NO RESULT>",
                totals,
            )
            continue

        # Require an explicit successful status.
        status = result.get("status")

        if status != "success":
            print(
                f"\nFAILED: {filename} extraction status is {status}."
            )

            record_failure(
                failures,
                filename,
                "document extraction",
                "success",
                status,
                totals,
            )
            continue

        compare_document(
            filename,
            expected_rows,
            result,
            failures,
            totals,
        )

    # Report results that are not represented in the answer key.
    unexpected_files = (
        set(extraction_results) - set(expected_documents)
    )

    for filename in sorted(unexpected_files):
        print(
            f"\nWARNING: {filename} was extracted but is not "
            "listed in the expected outcomes CSV."
        )

    print("\n" + "=" * 70)
    print("OVERALL RESULTS")
    print("=" * 70)

    accuracy = (
        totals["passed"] / totals["checks"] * 100
        if totals["checks"]
        else 0.0
    )

    failed_count = len(failures)

    print(f"Expected documents: {len(expected_documents)}")
    print(f"Extraction results: {len(extraction_results)}")
    print(f"Checks passed: {totals['passed']}")
    print(f"Checks performed: {totals['checks']}")
    print(f"Checks failed: {failed_count}")
    print(f"Field-level accuracy: {accuracy:.2f}%")

    if failures:

        print("\nMISMATCHES")
        print("-" * 70)

        for filename, field, expected, actual in failures:
            print(f"\nFile: {filename}")
            print(f"Field: {field}")
            print(f"Expected: {expected}")
            print(f"Actual: {actual}")

        print("\nComparison FAILED.")
        return 1

    print(
        "\nAll expected documents and fields passed comparison."
    )
    print("Comparison PASSED.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
