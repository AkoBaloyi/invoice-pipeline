
# Runbook

## General pipeline instructions

Use only the team's dedicated Gmail test account. Start with a dry run once it is implemented, inspect output and logs, then run normally.

Never use real invoices or commit credentials.

## PDF Text Extraction

The pipeline uses `pdfplumber` to extract selectable text and tables from digital PDF documents.

Pages containing fewer than 50 extracted characters are flagged for OCR.

## OCR Setup on Windows

OCR uses Tesseract OCR to recognise text from scanned PDF pages. Poppler is used by `pdf2image` to convert PDF pages into images.

### 1. Install Tesseract OCR

Install Tesseract OCR for Windows using the UB Mannheim installer:

https://github.com/UB-Mannheim/tesseract/wiki

During installation, include the English language data.

After installation, check that Tesseract is available:

```powershell
tesseract --version
```

If Windows cannot find Tesseract, add its installation directory to your PATH. The default location is:

`C:\Program Files\Tesseract-OCR`

Alternatively, configure its executable path through `pytesseract.pytesseract.tesseract_cmd`.

### 2. Install Poppler

Download the Windows build of Poppler:

https://github.com/oschwartz10612/poppler-windows/releases/

Extract the downloaded archive and add its `Library\bin` directory to your Windows PATH.

Verify the installation:

```powershell
pdftoppm -v
```

### 3. Install Python dependencies

Activate the project's virtual environment and install the requirements:

```powershell
pip install -r requirements.txt
```

The OCR-related Python packages are:

- `pdf2image`
- `pytesseract`
- `pdfplumber`

### 4. Verify OCR functionality

Run the PDF reader tests:

```powershell
python -m pytest tests/test_pdf_reader.py -v
```

The tests cover digital PDF extraction, scanned PDF OCR, mixed digital and scanned PDFs, and table extraction.

### 5. Troubleshooting

- If `tesseract --version` fails, check the Tesseract installation and PATH.
- If `pdftoppm -v` fails, check the Poppler installation and PATH.
- If Python cannot locate Tesseract, configure the executable path in `pytesseract`.
- If OCR returns poor results, check the PDF image quality and ensure the required language data is installed.
