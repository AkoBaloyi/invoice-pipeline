
from __future__ import annotations

import csv
import random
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


def sums(lines: list[dict]) -> tuple[float, float, float]:
    """Calculate subtotal, VAT and grand total for PDF generation."""

    subtotal = round(
        sum(item["line_total"] for item in lines),
        2,
    )

    tax_total = round(
        subtotal * TAX_RATE / 100,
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
) -> dict:
    """Build reusable structured document data."""

    if document_type not in ALLOWED_DOCUMENT_TYPES:
        raise ValueError(
            f"Unsupported document type: {document_type}"
        )

    subtotal, tax_total, grand_total = sums(lines)

    return {
        "document_type": document_type,
        "document_number": f"INV-2026-{number:05d}",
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
        "currency": CURRENCY,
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
            f'{item["unit_price"]:,.2f}',
            f'{item["line_total"]:,.2f}',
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


def draw_totals(pdf, lines):
    """Draw financial totals."""

    subtotal, tax_total, grand_total = sums(lines)

    pdf.setFont("Helvetica", 9)

    pdf.drawRightString(
        178 * mm,
        48 * mm,
        f"Subtotal: ZAR {subtotal:,.2f}",
    )

    pdf.drawRightString(
        178 * mm,
        40 * mm,
        f"VAT (15%): ZAR {tax_total:,.2f}",
    )

    pdf.setFont("Helvetica-Bold", 10)

    pdf.drawRightString(
        178 * mm,
        31 * mm,
        f"TOTAL: ZAR {grand_total:,.2f}",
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
# Main generation workflow
# ---------------------------------------------------------------------

def generate_all_samples():
    """Generate all eight sample PDFs and the answer key."""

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

    print("\nGenerated Role B samples 1–8:")

    for pdf_file in sorted(OUT.glob("sample_*.pdf")):
        print(" ", pdf_file.name)

    print("\nGenerated line-level answer key:")
    print(" ", key)


def main():
    generate_all_samples()


if __name__ == "__main__":
    main()
