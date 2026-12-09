
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd


RESULTS_FILE = Path("data/gemini_extraction_results.json")
EXPECTED_FILE = Path(
    "tests/expected_outputs/expected_outcomes_role_b.csv"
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


def is_missing(value):
    return value is None or pd.isna(value) or str(value).strip() == ""


def compare_values(expected, actual, field):
    """Compare two values, allowing a small numeric tolerance."""

    if is_missing(expected):
        return is_missing(actual)

    if is_missing(actual):
        return False

    if field in NUMERIC_FIELDS:
        try:
            expected_number = Decimal(str(expected))
            actual_number = Decimal(str(actual))

            return abs(expected_number - actual_number) <= TOLERANCE

        except (InvalidOperation, ValueError):
            return False

    return str(expected).strip().casefold() == str(actual).strip().casefold()


def main():
    if not RESULTS_FILE.exists():
        raise FileNotFoundError(RESULTS_FILE)

    if not EXPECTED_FILE.exists():
        raise FileNotFoundError(EXPECTED_FILE)

    results = json.loads(RESULTS_FILE.read_text(encoding="utf-8"))
    expected = pd.read_csv(EXPECTED_FILE)

    total_checks = 0
    passed_checks = 0
    failed_checks = []
    unavailable_fields = set()

    print("\nEXTRACTION ACCURACY REPORT")
    print("=" * 65)

    for result in results:
        filename = result["file_name"]
        extracted = result["extracted_data"]

        expected_rows = expected[
            expected["sample_file"] == filename
        ].copy()

        if expected_rows.empty:
            print(f"\n{filename}: No expected data found.")
            continue

        expected_rows = expected_rows.sort_values("line_number")
        expected_document = expected_rows.iloc[0]

        print(f"\nTesting: {filename}")

        # Compare document-level fields.
        for field in DOCUMENT_FIELDS:
            if field not in extracted:
                unavailable_fields.add(field)
                continue

            total_checks += 1
            expected_value = expected_document[field]
            actual_value = extracted[field]

            if compare_values(expected_value, actual_value, field):
                passed_checks += 1
            else:
                failed_checks.append(
                    (filename, field, expected_value, actual_value)
                )

        # Compare line items.
        actual_lines = extracted.get("lines", [])
        expected_lines = expected_rows.to_dict("records")

        if len(actual_lines) != len(expected_lines):
            failed_checks.append(
                (
                    filename,
                    "line_count",
                    len(expected_lines),
                    len(actual_lines),
                )
            )
            total_checks += 1
        else:
            total_checks += 1
            passed_checks += 1

        for index, expected_line in enumerate(expected_lines):
            if index >= len(actual_lines):
                break

            actual_line = actual_lines[index]

            for field in LINE_FIELDS:
                if field not in actual_line:
                    unavailable_fields.add(field)
                    continue

                total_checks += 1
                expected_value = expected_line[field]
                actual_value = actual_line[field]

                if compare_values(
                    expected_value,
                    actual_value,
                    field,
                ):
                    passed_checks += 1
                else:
                    failed_checks.append(
                        (
                            filename,
                            f"line {index + 1}: {field}",
                            expected_value,
                            actual_value,
                        )
                    )

        print(
            f"Expected lines: {len(expected_lines)} | "
            f"Extracted lines: {len(actual_lines)}"
        )

    print("\n" + "=" * 65)
    print("OVERALL RESULTS")
    print("=" * 65)

    accuracy = (
        passed_checks / total_checks * 100
        if total_checks
        else 0
    )

    print(f"Checks passed: {passed_checks}")
    print(f"Checks performed: {total_checks}")
    print(f"Checks failed: {len(failed_checks)}")
    print(f"Field-level accuracy: {accuracy:.2f}%")

    if unavailable_fields:
        print("\nFIELDS NOT AVAILABLE IN THE EXTRACTED DATA:")
        for field in sorted(unavailable_fields):
            print(f"- {field}")

    if failed_checks:
        print("\nMISMATCHES:")
        for filename, field, expected_value, actual_value in failed_checks:
            print(f"\nFile: {filename}")
            print(f"Field: {field}")
            print(f"Expected: {expected_value}")
            print(f"Actual: {actual_value}")
    else:
        print("\nNo mismatches found in the fields that were compared.")


if __name__ == "__main__":
    main()
