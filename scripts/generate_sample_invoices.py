
from __future__ import annotations

import csv
import random
import shutil
from collections.abc import Callable
from pathlib import Path

from PIL import Image
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle


# ---------------------------------------------------------------------
# Paths and configuration
# ---------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]

OUT = ROOT / "sample_data"
EXPECTED_DIR = ROOT / "tests" / "expected_outputs"

OUT.mkdir(parents=True, exist_ok=True)
EXPECTED_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_DOCUMENT_TYPES = {
    "INVOICE",
    "PO",
    "CREDIT_NOTE",
    "OTHER",
}

DOCUMENT_DATE = "2026-11-25"
DUE_DATE = "2026-12-25"
CURRENCY = "ZAR"
TAX_RATE = 15.0

SUPPLIERS = [
    (
        "Cape Freight Carriers (Pty) Ltd",
        "1 Harbour Road, Durban",
        "4120345678",
    ),
    (
        "Highveld Transport Solutions",
        "18 Foundry Lane, Johannesburg",
        "4987654321",
    ),
    (
        "Karoo Logistics Group",
        "7 Market Street, Bloemfontein",
        "4011223344",
    ),
    (
        "Coastal Haulage Services",
        "22 Dock Road, Gqeberha",
        "4099887766",
    ),
]

CLIENT = (
    "Highveld Retail Group",
    "2 Main Road, Johannesburg",
)

SHIPMENT_REFERENCES = {
    1: "SHP-2026-001",
    2: "SHP-2026-002",
    3: "SHP-2026-003",
    4: "SHP-2026-004",
    5: "SHP-2026-005",
    6: "SHP-2026-006",
    7: "SHP-2026-007",
    8: "SHP-2026-008",
    11: "SHP-2026-011",
    12: "SHP-2026-001",  # the credit note is for sample 1's shipment
    14: "SHP-2026-014",
    15: "SHP-2026-015",
}

COLS = [
    "sample_file",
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
    "confidence",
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


# ---------------------------------------------------------------------
# Reusable data-generation helpers
# ---------------------------------------------------------------------

def make_lines(n: int, seed: int) -> list[dict]:
    """Create reproducible synthetic invoice line items."""

    rng = random.Random(seed)

    catalogue = [
        (
            "Container transport Durban to Johannesburg",
            "FRT-20FT",
            "container",
            14500,
        ),
        ("Fuel surcharge", None, "each", 2400),
        ("Warehouse handling", "WH-HND", "pallet", 350),
        ("Documentation fee", "DOC-01", "each", 480),
        ("Road freight insurance", "INS-ROAD", "shipment", 620),
        ("Loading and offloading", "LOAD-02", "hour", 850),
        ("Cross-docking service", "CD-11", "pallet", 190),
    ]

    rows = []

    for index in range(n):
        description, code, unit, base_price = catalogue[
            index % len(catalogue)
        ]

        quantity = rng.randint(1, 3)

        unit_price = round(
            base_price * rng.uniform(0.9, 1.1),
            2,
        )

        line_total = round(
            quantity * unit_price,
            2,
        )

        rows.append({
            "line_number": index + 1,
            "item_code": code,
            "description": description,
            "quantity": quantity,
            "unit_of_measure": unit,
            "unit_price": unit_price,

            # No discount is printed in the generated documents.
            "line_discount": None,

            "line_tax_rate": TAX_RATE,
            "line_total": line_total,
        })

    return rows


def sums(
    lines: list[dict],
    tax_rate: float = TAX_RATE,
) -> tuple[float, float, float]:
    """Calculate subtotal, VAT and grand total for PDF generation."""

    subtotal = round(
        sum(item["line_total"] for item in lines),
        2,
    )

    tax_total = round(
        subtotal * tax_rate / 100,
        2,
    )

    grand_total = round(
        subtotal + tax_total,
        2,
    )

    return subtotal, tax_total, grand_total


def build_document(
    number: int,
    document_type: str,
    supplier: tuple,
    lines: list[dict],
    po_number: str | None = None,
    *,
    document_number: str | None = None,
    currency: str = CURRENCY,
    tax_rate: float = TAX_RATE,
) -> dict:
    """Build reusable structured document data."""

    if document_type not in ALLOWED_DOCUMENT_TYPES:
        raise ValueError(
            f"Unsupported document type: {document_type}"
        )

    subtotal, tax_total, grand_total = sums(lines, tax_rate)

    return {
        "document_type": document_type,
        "document_number": document_number or f"INV-2026-{number:05d}",
        "po_number": po_number,
        "document_date": DOCUMENT_DATE,
        "due_date": (
            DUE_DATE if document_type == "INVOICE" else None
        ),
        "supplier_name": supplier[0],
        "supplier_address": supplier[1],
        "supplier_tax_id": supplier[2],
        "client_name": CLIENT[0],
        "client_address": CLIENT[1],
        "currency": currency,
        "subtotal": subtotal,
        "tax_total": tax_total,
        "grand_total": grand_total,
        "shipment_ref": SHIPMENT_REFERENCES[number],
        "confidence": None,
        "lines": lines,
    }


# ---------------------------------------------------------------------
# PDF layout helpers
# ---------------------------------------------------------------------

def format_amount(amount: float) -> str:
    """Format money with a comma for thousands: 1234.5 becomes 1,234.50."""

    return f"{amount:,.2f}"


def draw_header(
    pdf,
    supplier,
    title,
    number,
    right=False,
    po=None,
    shipment_ref=None,
):
    """Draw supplier and document information."""

    width, height = A4
    x = width - 18 * mm if right else 18 * mm

    draw_text = (
        pdf.drawRightString
        if right
        else pdf.drawString
    )

    pdf.setFont("Helvetica-Bold", 14)
    draw_text(
        x,
        height - 22 * mm,
        supplier[0],
    )

    pdf.setFont("Helvetica", 9)

    draw_text(
        x,
        height - 29 * mm,
        supplier[1],
    )

    draw_text(
        x,
        height - 35 * mm,
        "Tax ID: " + supplier[2],
    )

    pdf.setFont("Helvetica-Bold", 17)

    pdf.drawString(
        18 * mm,
        height - 55 * mm,
        title,
    )

    pdf.setFont("Helvetica", 9)

    pdf.drawString(
        18 * mm,
        height - 64 * mm,
        "Document number: " + number,
    )

    pdf.drawString(
        18 * mm,
        height - 71 * mm,
        "Document date: " + DOCUMENT_DATE,
    )

    if title.startswith("TAX INVOICE"):
        pdf.drawString(
            18 * mm,
            height - 78 * mm,
            "Due date: " + DUE_DATE,
        )

    pdf.drawString(
        18 * mm,
        height - 85 * mm,
        "Bill to: " + CLIENT[0],
    )

    pdf.drawString(
        18 * mm,
        height - 92 * mm,
        "Client address: " + CLIENT[1],
    )

    if po:
        pdf.drawString(
            18 * mm,
            height - 99 * mm,
            "Customer PO reference: " + po,
        )

    if shipment_ref:
        shipment_y = 106 if po else 99

        pdf.drawString(
            18 * mm,
            height - shipment_y * mm,
            "Shipment reference: " + shipment_ref,
        )


def draw_table(
    pdf,
    lines,
    layout=0,
    y=None,
    money=format_amount,
):
    """Draw line items using one of four invoice layouts."""

    headings = [
        [
            "Line",
            "Code",
            "Description",
            "Qty",
            "Unit",
            "Unit price",
            "Line total",
        ],
        [
            "No.",
            "Stock code",
            "Details",
            "Units",
            "UOM",
            "Rate",
            "Amount",
        ],
        [
            "Item",
            "Code",
            "Service description",
            "Pcs",
            "Unit",
            "Price",
            "Net",
        ],
        [
            "Line",
            "SKU",
            "Description",
            "Qty",
            "Measure",
            "Unit price",
            "Line total",
        ],
    ][layout]

    data = [headings]

    for item in lines:
        data.append([
            str(item["line_number"]),
            item["item_code"] or "",
            item["description"],
            str(item["quantity"]),
            item["unit_of_measure"],
            money(item["unit_price"]),
            money(item["line_total"]),
        ])

    widths = [
        12 * mm,
        20 * mm,
        65 * mm,
        13 * mm,
        22 * mm,
        25 * mm,
        25 * mm,
    ]

    table = Table(
        data,
        colWidths=widths,
        repeatRows=1,
    )

    style = [
        (
            "BACKGROUND",
            (0, 0),
            (-1, 0),
            colors.HexColor("#e8eef5"),
        ),
        (
            "FONTNAME",
            (0, 0),
            (-1, 0),
            "Helvetica-Bold",
        ),
        (
            "FONTSIZE",
            (0, 0),
            (-1, -1),
            7,
        ),
        (
            "VALIGN",
            (0, 0),
            (-1, -1),
            "MIDDLE",
        ),
        (
            "BOTTOMPADDING",
            (0, 0),
            (-1, -1),
            5,
        ),
        (
            "LEFTPADDING",
            (0, 0),
            (-1, -1),
            3,
        ),
        (
            "RIGHTPADDING",
            (0, 0),
            (-1, -1),
            3,
        ),
    ]

    if layout in (0, 2):
        style.append(
            (
                "GRID",
                (0, 0),
                (-1, -1),
                0.4,
                colors.grey,
            )
        )
    else:
        style.append(
            (
                "LINEBELOW",
                (0, 0),
                (-1, 0),
                0.8,
                colors.black,
            )
        )

    table.setStyle(TableStyle(style))

    _, table_height = table.wrapOn(pdf, *A4)

    table_y = (
        y
        if y is not None
        else A4[1] - 112 * mm
    )

    table.drawOn(
        pdf,
        13 * mm,
        table_y - table_height,
    )


def draw_totals(
    pdf,
    lines,
    totals=None,
    currency=CURRENCY,
    tax_rate=TAX_RATE,
    money=format_amount,
):
    """Draw financial totals.

    Pass totals to print exact amounts, including deliberately wrong ones.
    """

    subtotal, tax_total, grand_total = totals or sums(lines, tax_rate)

    pdf.setFont("Helvetica", 9)

    pdf.drawRightString(
        178 * mm,
        48 * mm,
        f"Subtotal: {currency} {money(subtotal)}",
    )

    pdf.drawRightString(
        178 * mm,
        40 * mm,
        f"VAT ({tax_rate:g}%): {currency} {money(tax_total)}",
    )

    pdf.setFont("Helvetica-Bold", 10)

    pdf.drawRightString(
        178 * mm,
        31 * mm,
        f"TOTAL: {currency} {money(grand_total)}",
    )


# ---------------------------------------------------------------------
# PDF generation
# ---------------------------------------------------------------------

def create_invoice(
    path,
    no,
    layout=0,
    n=2,
    po=None,
):
    """Generate an invoice PDF and return its source data."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    supplier = SUPPLIERS[(no - 1) % len(SUPPLIERS)]
    lines = make_lines(n, no)

    number = f"INV-2026-{no:05d}"
    shipment_ref = SHIPMENT_REFERENCES[no]

    pdf = canvas.Canvas(
        str(path),
        pagesize=A4,
        invariant=True,
    )

    draw_header(
        pdf,
        supplier,
        "TAX INVOICE",
        number,
        right=(layout == 2),
        po=po,
        shipment_ref=shipment_ref,
    )

    if n <= 10:
        table_y = (119 if po else 112) * mm

        draw_table(
            pdf,
            lines,
            layout,
            y=A4[1] - table_y,
        )

        draw_totals(pdf, lines)

        pdf.setFont("Helvetica-Oblique", 8)

        pdf.drawString(
            18 * mm,
            18 * mm,
            "Synthetic test document",
        )

        pdf.save()

    else:
        # Page 1: first 12 line items.
        draw_table(
            pdf,
            lines[:12],
            layout,
            y=A4[1] - 112 * mm,
        )

        pdf.showPage()

        # Page 2: remaining 12 line items and totals.
        draw_header(
            pdf,
            supplier,
            "TAX INVOICE - CONTINUED",
            number,
            shipment_ref=shipment_ref,
        )

        draw_table(
            pdf,
            lines[12:],
            layout,
            y=A4[1] - 112 * mm,
        )

        draw_totals(pdf, lines)

        pdf.save()

    return supplier, lines, number


def create_po(path, no):
    """Generate a purchase order PDF."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    supplier = SUPPLIERS[1]
    lines = make_lines(3, no)

    number = f"PO-2026-{no:05d}"
    shipment_ref = SHIPMENT_REFERENCES[no]

    pdf = canvas.Canvas(
        str(path),
        pagesize=A4,
        invariant=True,
    )

    draw_header(
        pdf,
        supplier,
        "PURCHASE ORDER",
        number,
        shipment_ref=shipment_ref,
    )

    draw_table(
        pdf,
        lines,
        y=A4[1] - 112 * mm,
    )

    draw_totals(pdf, lines)

    pdf.setFont("Helvetica", 9)

    pdf.drawString(
        18 * mm,
        25 * mm,
        "Please supply the goods/services listed.",
    )

    pdf.save()

    return supplier, lines, number


def add_deterministic_noise(
    image: Image.Image,
    seed: int = 6,
    strength: int = 8,
) -> Image.Image:
    """Add subtle, reproducible grayscale noise to a scanned page."""

    image = image.convert("RGB")
    rng = random.Random(seed)

    noise = Image.new("L", image.size)

    noise_values = [
        rng.randint(
            128 - strength,
            128 + strength,
        )
        for _ in range(image.width * image.height)
    ]

    noise.putdata(noise_values)

    noise_rgb = noise.convert("RGB")

    noisy_image = Image.blend(
        image,
        noise_rgb,
        alpha=0.035,
    )

    noise.close()
    noise_rgb.close()

    return noisy_image


def scanned_pdf(source, target):
    """Convert an invoice into a raster-only scanned-style PDF."""

    from pdf2image import convert_from_path

    source = Path(source)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)

    pdf = canvas.Canvas(
        str(target),
        pagesize=A4,
        invariant=True,
    )

    pages = convert_from_path(
        str(source),
        dpi=150,
    )

    try:
        for page_number, page in enumerate(pages):
            rotated = page.convert("RGB").rotate(
                0.6,
                resample=Image.Resampling.BICUBIC,
                fillcolor="white",
            )

            noisy = add_deterministic_noise(
                rotated,
                seed=6 + page_number,
            )

            try:
                pdf.drawImage(
                    ImageReader(noisy),
                    0,
                    0,
                    width=A4[0],
                    height=A4[1],
                )

                pdf.showPage()

            finally:
                rotated.close()
                noisy.close()

            page.close()

    finally:
        pdf.save()

        for page in pages:
            try:
                page.close()
            except Exception:
                pass


# ---------------------------------------------------------------------
# Expected outcomes
# ---------------------------------------------------------------------

def write_rows(
    writer,
    filename,
    document,
):
    """Write one answer-key row per line item."""

    lines = document["lines"]

    for line in lines or [None]:
        row = {
            "sample_file": filename,
            "document_type": document["document_type"],
            "document_number": document["document_number"],
            "po_number": document["po_number"] or "",
            "document_date": document["document_date"],
            "due_date": document["due_date"] or "",
            "supplier_name": document["supplier_name"],
            "supplier_tax_id": document["supplier_tax_id"],
            "supplier_address": document["supplier_address"],
            "client_name": document["client_name"],
            "client_address": document["client_address"],
            "currency": document["currency"],
            "subtotal": f'{document["subtotal"]:.2f}',
            "tax_total": f'{document["tax_total"]:.2f}',
            "grand_total": f'{document["grand_total"]:.2f}',
            "shipment_ref": document["shipment_ref"],
            "confidence": "",
        }

        if line is not None:
            row.update({
                "line_number": line["line_number"],
                "item_code": line["item_code"] or "",
                "description": line["description"],
                "quantity": line["quantity"],
                "unit_of_measure": line["unit_of_measure"],
                "unit_price": f'{line["unit_price"]:.2f}',

                # No discount is printed on the PDF.
                "line_discount": "",

                # A uniform VAT rate of 15% is printed.
                "line_tax_rate": f'{line["line_tax_rate"]:.2f}',

                "line_total": f'{line["line_total"]:.2f}',
            })

        writer.writerow(row)


# ---------------------------------------------------------------------
# Samples 9-15: duplicates, credit note, flyer and failure cases
# ---------------------------------------------------------------------

ROTTERDAM_SUPPLIER = (
    "Rotterdam Port Logistics B.V.",
    "Waalhaven Zuidzijde 12, 3089 JH Rotterdam, Netherlands",
    "NL853912674B01",
)

EUR_VAT_RATE = 21.0

# Swaps "," and "." in one pass, so "3,515.05" becomes "3.515,05".
EUROPEAN_SEPARATORS = str.maketrans(",.", ".,")


def format_european(amount: float) -> str:
    """Format money the way most of Europe writes it: 3515.05 becomes 3.515,05."""

    return format_amount(amount).translate(EUROPEAN_SEPARATORS)


def line_item(
    line_number: int,
    item_code: str | None,
    description: str,
    quantity: int,
    unit_of_measure: str,
    unit_price: float,
    tax_rate: float = TAX_RATE,
) -> dict:
    """Build one line item from fixed values that are easy to check by hand."""

    return {
        "line_number": line_number,
        "item_code": item_code,
        "description": description,
        "quantity": quantity,
        "unit_of_measure": unit_of_measure,
        "unit_price": unit_price,

        # No discount is printed, like on samples 1 to 8.
        "line_discount": None,

        "line_tax_rate": tax_rate,
        "line_total": round(quantity * unit_price, 2),
    }


def create_document_pdf(
    path: Path,
    document: dict,
    layout: int = 0,
    title: str = "TAX INVOICE",
    money: Callable[[float], str] = format_amount,
    tax_rate: float = TAX_RATE,
    note: str | None = None,
) -> None:
    """Draw a one-page document from the same dict the answer key uses.

    Because the PDF and the answer key come from one dict, they cannot disagree.
    """

    supplier = (
        document["supplier_name"],
        document["supplier_address"],
        document["supplier_tax_id"],
    )

    pdf = canvas.Canvas(
        str(path),
        pagesize=A4,
        invariant=True,
    )

    draw_header(
        pdf,
        supplier,
        title,
        document["document_number"],
        right=(layout == 2),
        shipment_ref=document["shipment_ref"],
    )

    if note:
        # Below the shipment reference and above the table.
        pdf.setFont("Helvetica", 9)
        pdf.drawString(18 * mm, A4[1] - 106 * mm, note)

    draw_table(pdf, document["lines"], layout, money=money)

    draw_totals(
        pdf,
        document["lines"],
        totals=(document["subtotal"], document["tax_total"], document["grand_total"]),
        currency=document["currency"],
        tax_rate=tax_rate,
        money=money,
    )

    pdf.setFont("Helvetica-Oblique", 8)
    pdf.drawString(18 * mm, 18 * mm, "Synthetic test document")

    pdf.save()


def create_flyer(path: Path) -> None:
    """Draw a marketing flyer. It shows prices, but no document number, bill-to or totals."""

    height = A4[1]

    pdf = canvas.Canvas(
        str(path),
        pagesize=A4,
        invariant=True,
    )

    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(18 * mm, height - 30 * mm, "Karoo Logistics Group")

    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(18 * mm, height - 42 * mm, "Year-end freight specials")

    offers = [
        "Durban to Johannesburg, 20ft container: from R 13,999",
        "Cape Town to Bloemfontein, 40ft container: from R 18,500",
        "Free warehouse storage for your first 7 days",
        "Book before 15 December 2026 and save 10%",
    ]

    pdf.setFont("Helvetica", 11)
    for row, offer in enumerate(offers):
        pdf.drawString(24 * mm, height - (60 + row * 10) * mm, "- " + offer)

    pdf.drawString(18 * mm, height - 110 * mm, "To book, email sales@karoo-logistics.example")

    pdf.setFont("Helvetica-Oblique", 8)
    pdf.drawString(18 * mm, 18 * mm, "Synthetic test document")

    pdf.save()


def generate_role_c_samples(writer, original_file: str, original: dict) -> None:
    """Generate samples 9 to 15 and write their answer-key rows.

    original_file and original are sample 1's file name and data.
    """

    # Sample 9: a byte-for-byte copy of sample 1, so its SHA-256 hash matches.
    filename = "sample_09_exact_duplicate_of_01.pdf"
    shutil.copyfile(OUT / original_file, OUT / filename)
    write_rows(writer, filename, original)

    # Sample 10: the same invoice in another layout. The file hash is different,
    # but the business key (supplier + number + type) matches sample 1.
    filename = "sample_10_reexported_duplicate_of_01.pdf"
    create_document_pdf(OUT / filename, original, layout=3)
    write_rows(writer, filename, original)

    # Sample 11: sample 1's invoice number from another supplier. Not a duplicate.
    filename = "sample_11_same_number_other_supplier.pdf"
    document = build_document(
        11,
        "INVOICE",
        SUPPLIERS[2],
        [
            line_item(1, "FRT-40FT", "40ft container, Cape Town to Bloemfontein", 1, "container", 18950.00),
            line_item(2, None, "Toll fees", 1, "each", 640.00),
        ],
        document_number=original["document_number"],
    )
    create_document_pdf(OUT / filename, document, layout=1)
    write_rows(writer, filename, document)

    # Sample 12: a credit note refunding sample 1's fuel surcharge, so its amounts are negative.
    filename = "sample_12_credit_note.pdf"
    surcharge = original["lines"][1]
    document = build_document(
        12,
        "CREDIT_NOTE",
        SUPPLIERS[0],
        [
            line_item(1, None, "Credit: fuel surcharge charged twice", 1, "each", -surcharge["unit_price"]),
        ],
        document_number="CN-2026-00012",
    )
    create_document_pdf(
        OUT / filename,
        document,
        title="CREDIT NOTE",
        note="Credit for invoice: " + original["document_number"],
    )
    write_rows(writer, filename, document)

    # Sample 13: a marketing flyer, which must be classified as OTHER.
    filename = "sample_13_marketing_flyer.pdf"
    create_flyer(OUT / filename)
    writer.writerow({"sample_file": filename, "document_type": "OTHER"})

    # Sample 14: 8,500.00 + 1,275.00 is 9,775.00, but the document prints 9,975.00,
    # so validation must send it to review as TOTAL_MISMATCH.
    filename = "sample_14_wrong_total.pdf"
    document = build_document(
        14,
        "INVOICE",
        SUPPLIERS[3],
        [
            line_item(1, "FRT-20FT", "Container shipment Durban", 1, "container", 8000.00),
            line_item(2, None, "Fuel surcharge", 1, "each", 500.00),
        ],
    )
    document["grand_total"] = 9975.00
    create_document_pdf(OUT / filename, document, layout=2)
    write_rows(writer, filename, document)

    # Sample 15: a euro invoice that writes amounts with comma decimals, e.g. 3.515,05.
    filename = "sample_15_foreign_currency_eur.pdf"
    document = build_document(
        15,
        "INVOICE",
        ROTTERDAM_SUPPLIER,
        [
            line_item(1, "THC-40", "Terminal handling, Rotterdam", 2, "container", 1234.50, EUR_VAT_RATE),
            line_item(2, "DOC-EXP", "Export customs documentation", 1, "each", 185.00, EUR_VAT_RATE),
            line_item(3, "STOR-D", "Port storage", 4, "day", 62.75, EUR_VAT_RATE),
        ],
        currency="EUR",
        tax_rate=EUR_VAT_RATE,
    )
    create_document_pdf(OUT / filename, document, money=format_european, tax_rate=EUR_VAT_RATE)
    write_rows(writer, filename, document)


# ---------------------------------------------------------------------
# Main generation workflow
# ---------------------------------------------------------------------

def generate_all_samples():
    """Generate all fifteen sample PDFs and the line-level answer key."""

    key = EXPECTED_DIR / "expected_outcomes_role_b.csv"

    with key.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=COLS,
        )

        writer.writeheader()

        # Samples 9-15 are built from sample 1, so keep each sample's file name and data.
        written = {}

        # Samples 1–4: four different invoice layouts.
        for no, layout in enumerate(range(4), 1):
            filename = (
                f"sample_{no:02d}_invoice_layout_{'abcd'[layout]}.pdf"
            )

            supplier, lines, _ = create_invoice(
                OUT / filename,
                no,
                layout,
            )

            document = build_document(
                no,
                "INVOICE",
                supplier,
                lines,
            )

            write_rows(
                writer,
                filename,
                document,
            )

            written[no] = (filename, document)

        # Sample 5: multipage invoice with 24 line items.
        filename = "sample_05_multipage_24_lines.pdf"

        supplier, lines, _ = create_invoice(
            OUT / filename,
            5,
            0,
            n=24,
        )

        document = build_document(
            5,
            "INVOICE",
            supplier,
            lines,
        )

        write_rows(
            writer,
            filename,
            document,
        )

        # Sample 6: scanned/raster-only invoice.
        filename = "sample_06_scanned_invoice.pdf"
        temp = OUT / "_sample_06_source.pdf"

        try:
            supplier, lines, _ = create_invoice(
                temp,
                6,
                1,
            )

            scanned_pdf(
                temp,
                OUT / filename,
            )

        finally:
            if temp.exists():
                temp.unlink()

        document = build_document(
            6,
            "INVOICE",
            supplier,
            lines,
        )

        write_rows(
            writer,
            filename,
            document,
        )

        # Sample 7: purchase order.
        filename = "sample_07_purchase_order.pdf"

        supplier, lines, number = create_po(
            OUT / filename,
            7,
        )

        document = build_document(
            7,
            "PO",
            supplier,
            lines,
        )

        # A PO's own number belongs in document_number.
        document["document_number"] = number
        document["due_date"] = None

        write_rows(
            writer,
            filename,
            document,
        )

        # Sample 8: invoice with an associated PO reference.
        filename = "sample_08_invoice_with_po_reference.pdf"

        po_number = "PO-2026-00421"

        supplier, lines, _ = create_invoice(
            OUT / filename,
            8,
            2,
            po=po_number,
        )

        document = build_document(
            8,
            "INVOICE",
            supplier,
            lines,
            po_number=po_number,
        )

        write_rows(
            writer,
            filename,
            document,
        )

        # Samples 9–15: duplicates, credit note, flyer and failure cases.
        generate_role_c_samples(writer, *written[1])

    print("\nGenerated samples:")

    for pdf_file in sorted(OUT.glob("sample_*.pdf")):
        print(" ", pdf_file.name)

    print("\nGenerated line-level answer key:")
    print(" ", key)


def main():
    generate_all_samples()


if __name__ == "__main__":
    main()
