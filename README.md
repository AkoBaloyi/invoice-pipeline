# Logistics Invoice Extraction Pipeline

Python project that reads a dedicated Gmail test inbox, extracts invoice and purchase-order line items from PDF attachments, writes safe CSV outputs, and avoids duplicate processing.

## Team

- Ako
- Mandisa
- Moji

## Quick start

1. Create and activate a virtual environment: `python -m venv .venv`
2. Install packages: `pip install -r requirements.txt`
3. Copy `.env.example` to `.env` and add only your own credentials.
4. Put your Google OAuth `credentials.json` in the project root. Never commit it.
5. Run tests: `pytest`

## Synthetic invoice samples

The project includes fifteen synthetic logistics PDFs for testing extraction, validation and duplicate detection.

Samples 1–8 cover:
- Four different supplier invoice layouts.
- A multipage invoice containing 24 line items.
- A scanned-style invoice for OCR testing.
- A purchase order.
- An invoice containing a purchase-order reference.

Samples 9–15 cover the duplicate and failure cases:

| Sample | What it is | Expected result |
|---|---|---|
| 9 | Exact copy of sample 1 | Duplicate, caught by the file hash |
| 10 | Sample 1 re-exported in another layout | Duplicate, caught by the business key |
| 11 | Sample 1's invoice number from a different supplier | Processed (not a duplicate) |
| 12 | Credit note with negative amounts | Processed |
| 13 | Marketing flyer | Needs review: `NOT_AN_INVOICE` |
| 14 | Invoice whose printed total is wrong | Needs review: `TOTAL_MISMATCH` |
| 15 | Euro invoice with comma decimals (`3.515,05`) | Processed |

Samples 9 and 10 are only duplicates if sample 1 is processed first. To test the forwarded copy, forward the email that contains sample 1. The test inbox also needs emails with no attachment, with only a `.docx` or `.png`, and with two PDFs in one email.

To generate all fifteen samples, run the following command from the repository root:

```bash
python scripts/generate_sample_invoices.py
```

The generator is reproducible: running it again gives byte-identical files.

Generated files are saved in:
- `sample_data/` – the fifteen PDF samples.
- `tests/expected_outputs/expected_outcomes_role_b.csv` – the line-level expected extraction results.

`tests/expected_outputs/expected_routing.csv` lists, by hand, where each sample should end up: the result, Gmail label, read state, reason code, and which original a duplicate matches. `tests/test_sample_data.py` checks that the samples and both answer keys agree.

The generator also provides reusable helper functions that can be imported when generating additional sample invoices. Importing the script does not automatically generate files.

## Project reference checklist

The project brief's earlier-sprint milestones are reference material only. We are continuing this project in the current sprint and will agree the next work together.

## Git workflow

- Do not push directly to `main`.
- Use `feature/`, `fix/`, `docs/`, or `test/` branches.
- Every pull request needs one approval from a teammate.
- Never commit `.env`, OAuth credentials, tokens, real invoices, or real client data.