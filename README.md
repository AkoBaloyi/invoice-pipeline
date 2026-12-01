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

The project includes eight synthetic logistics invoice and purchase-order PDFs for testing document extraction.

The samples cover:
- Four different supplier invoice layouts.
- A multipage invoice containing 24 line items.
- A scanned-style invoice for OCR testing.
- A purchase order.
- An invoice containing a purchase-order reference.

To generate samples 1–8, run the following command from the repository root:

```bash
python scripts/generate_sample_invoices.py
```

Generated files are saved in:
- `sample_data/` – the eight PDF samples.
- `tests/expected_outputs/expected_outcomes_role_b.csv` – the line-level expected extraction results.

The generator also provides reusable helper functions that can be imported when generating additional sample invoices. Importing the script does not automatically generate files.

## Project reference checklist

The project brief's earlier-sprint milestones are reference material only. We are continuing this project in the current sprint and will agree the next work together.

## Git workflow

- Do not push directly to `main`.
- Use `feature/`, `fix/`, `docs/`, or `test/` branches.
- Every pull request needs one approval from a teammate.
- Never commit `.env`, OAuth credentials, tokens, real invoices, or real client data.