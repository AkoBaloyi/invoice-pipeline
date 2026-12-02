from PIL import Image, ImageDraw
from reportlab.pdfgen import canvas

from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
from reportlab.lib import colors

from invoicebot.ocr import extract_text_with_ocr
from reportlab.pdfgen import canvas

from invoicebot.pdf_reader import extract_text_from_pdf


def create_test_pdf(path, text=None):
    pdf = canvas.Canvas(str(path))

    if text:
        pdf.drawString(100, 750, text)

    pdf.showPage()
    pdf.save()



def test_extracts_text_from_digital_pdf(tmp_path):
    pdf_path = tmp_path / "digital_invoice.pdf"

    invoice_text = (
        "INVOICE NUMBER: INV-001 "
        "SUPPLIER: Example Logistics "
        "DATE: 30 November 2026 "
        "TOTAL: R1500.00"
    )

    create_test_pdf(pdf_path, invoice_text)

    result = extract_text_from_pdf(pdf_path)

    assert result["file_name"] == "digital_invoice.pdf"
    assert result["page_count"] == 1
    assert len(result["pages"]) == 1
    assert invoice_text in result["text"]
    assert result["character_count"] == len(result["text"])
    assert result["pages"][0]["character_count"] >= 50
    assert result["pages_needing_ocr"] == []
    assert "tables" in result["pages"][0]

def test_flags_scanned_page_for_ocr(tmp_path):
    pdf_path = tmp_path / "scanned_invoice.pdf"
    create_test_pdf(pdf_path)

    result = extract_text_from_pdf(pdf_path)

    assert result["text"] == ""
    assert result["pages_needing_ocr"] == [1]
    assert result["pages"][0]["needs_ocr"] is True


def test_missing_pdf_raises_error(tmp_path):
    pdf_path = tmp_path / "missing.pdf"

    try:
        extract_text_from_pdf(pdf_path)
        assert False, "Expected FileNotFoundError"
    except FileNotFoundError:
        pass


def test_ocr_extracts_text_from_scanned_pdf(tmp_path):
    image = Image.new("RGB", (1600, 600), "white")
    draw = ImageDraw.Draw(image)

    draw.text(
        (100, 100),
        "INVOICE NUMBER: INV-2026-001",
        fill="black",
    )
    draw.text(
        (100, 200),
        "TOTAL: R1500.00",
        fill="black",
    )

    image_path = tmp_path / "scanned_invoice.png"
    image.save(image_path)

    pdf_path = tmp_path / "scanned_invoice.pdf"
    pdf = canvas.Canvas(str(pdf_path))
    pdf.drawImage(str(image_path), 0, 0, width=600, height=225)
    pdf.showPage()
    pdf.save()

    result = extract_text_with_ocr(pdf_path, page_numbers=[1])

    assert len(result) == 1
    assert result[0]["page_number"] == 1
    assert "INV-2026-001" in result[0]["text"]
    assert "R1500.00" in result[0]["text"]


def test_mixed_digital_and_scanned_pdf_uses_ocr(tmp_path):
    # Create an image containing scanned invoice text.
    image = Image.new("RGB", (1600, 600), "white")
    draw = ImageDraw.Draw(image)

    draw.text(
        (100, 100),
        "INVOICE NUMBER: INV-2026-002",
        fill="black",
    )
    draw.text(
        (100, 200),
        "TOTAL: R2500.00",
        fill="black",
    )

    image_path = tmp_path / "scanned_page.png"
    image.save(image_path)

    # Create a two-page PDF:
    # Page 1 is digital; page 2 is scanned.
    pdf_path = tmp_path / "mixed_invoice.pdf"
    pdf = canvas.Canvas(str(pdf_path))

    pdf.drawString(
        100,
        750,
        "INVOICE NUMBER: INV-2026-001 SUPPLIER: Example Logistics "
        "DATE: 30 November 2026 TOTAL: R1500.00",
    )
    pdf.showPage()

    pdf.drawImage(
        str(image_path),
        0,
        0,
        width=600,
        height=225,
    )
    pdf.showPage()
    pdf.save()

    # Extract the PDF with OCR enabled.
    result = extract_text_from_pdf(pdf_path, use_ocr=True)

    assert result["page_count"] == 2
    assert result["pages_needing_ocr"] == [2]
    assert result["ocr_pages_processed"] == [2]

    assert result["pages"][0]["extraction_method"] == "pdfplumber"
    assert result["pages"][1]["extraction_method"] == "ocr"

    assert "INV-2026-001" in result["pages"][0]["text"]
    assert "INV-2026-002" in result["pages"][1]["text"]

    assert "INV-2026-001" in result["text"]
    assert "INV-2026-002" in result["text"]

def test_extracts_tables_from_pdf(tmp_path):
    pdf_path = tmp_path / "invoice_with_table.pdf"

    data = [
        ["Description", "Quantity", "Unit Price", "Total"],
        ["Transport", "2", "R500.00", "R1000.00"],
        ["Packaging", "5", "R100.00", "R500.00"],
    ]

    document = SimpleDocTemplate(str(pdf_path))
    table = Table(data)

    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 1, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))

    document.build([table])

    result = extract_text_from_pdf(pdf_path)

    assert result["page_count"] == 1
    assert len(result["pages"][0]["tables"]) > 0

    extracted_table = result["pages"][0]["tables"][0]

    assert extracted_table[0][0] == "Description"
    assert extracted_table[1][0] == "Transport"
    assert extracted_table[1][3] == "R1000.00"
