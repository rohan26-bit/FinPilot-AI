"""Generate 14 additional unseen synthetic receipt layouts for independent OCR evaluation
(kept strictly separate from the original 32 fixtures).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "tests" / "evaluation" / "receipts_unseen"
FILES_DIR = OUT_DIR / "files"


def _font(size: int = 20, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    cands = (
        ["C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/arialbd.ttf"]
        if bold
        else ["C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/calibri.ttf"]
    )
    for fp in cands:
        p = Path(fp)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _render_layout(
    lines: list[str],
    *,
    width: int = 620,
    font_size: int = 21,
    bg: tuple[int, int, int] = (252, 250, 245),
    rotate_deg: int = 0,
    blur: float = 0.0,
    low_contrast: bool = False,
) -> Image.Image:
    lh = font_size + 15
    h = max(260, 70 + lh * len(lines))
    img = Image.new("RGB", (width, h), bg)
    draw = ImageDraw.Draw(img)
    fh = _font(font_size + 5, bold=True)
    fb = _font(font_size, bold=False)
    y = 32
    for i, ln in enumerate(lines):
        draw.text((34, y), ln, fill=(18, 22, 28), font=fh if i == 0 else fb)
        y += lh
        if i == 0:
            draw.line([(30, y - 6), (width - 30, y - 6)], fill=(120, 120, 120), width=1)
    if low_contrast:
        img = ImageEnhance.Contrast(img).enhance(0.5)
    if blur > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur))
    if rotate_deg:
        img = img.rotate(rotate_deg, expand=True, fillcolor=bg)
    return img


def generate() -> list[dict[str, object]]:
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    specs = [
        ("ux_01_blue_tokai", "clean", "png", ["BLUE TOKAI COFFEE", "Tax Invoice: BTK-901", "Date: 08 Dec 2026", "Cold Brew: Rs. 290.00", "CGST 2.5%: Rs. 7.25", "SGST 2.5%: Rs. 7.25", "Amount Payable: Rs. 304.50"], "BLUE TOKAI COFFEE", "2026-12-08", 30450, "food", "INR", {}),
        ("ux_02_jiomart", "clean", "jpg", ["JIOMART GROCERIES", "Order ID: JM-44120", "Date: 2026-12-04", "Atta 5kg: Rs. 265.00", "Dal 2kg: Rs. 310.00", "Discount: Rs. 35.00", "Final Total: Rs. 540.00"], "JIOMART GROCERIES", "2026-12-04", 54000, "groceries", "INR", {}),
        ("ux_03_air_india", "clean", "png", ["AIR INDIA EXPRESS", "Receipt: AI-8832", "Date: 2026-11-19", "Base Fare: Rs. 4,200.00", "Taxes & Fees: Rs. 680.00", "Net Payable: Rs. 4,880.00"], "AIR INDIA EXPRESS", "2026-11-19", 488000, "travel", "INR", {}),
        ("ux_04_bookmyshow", "clean", "png", ["BOOKMYSHOW", "Invoice No: BMS-712", "Date: 2026-12-14", "Movie Ticket: Rs. 450.00", "Convenience Fee: Rs. 55.00", "Grand Total: Rs. 505.00"], "BOOKMYSHOW", "2026-12-14", 50500, "entertainment", "INR", {}),
        ("ux_05_tata_1mg", "clean", "png", ["TATA 1MG PHARMACY", "Inv: 1MG-3109", "Date: 2026-12-09", "Medicines: Rs. 612.40", "Total Payable: Rs. 612.40"], "TATA 1MG PHARMACY", "2026-12-09", 61240, "healthcare", "INR", {}),
        ("ux_06_spotify_sub", "clean", "webp", ["SPOTIFY INDIA", "Bill No: SPT-202612", "Date: 2026-12-01", "Monthly Plan: INR 119.00", "Grand Total: INR 119.00"], "SPOTIFY INDIA", "2026-12-01", 11900, "subscriptions", "INR", {}),
        ("ux_07_coursera_edu", "clean", "png", ["COURSERA", "Receipt: CRS-551", "Date: 2026-12-06", "Course Fee: Rs. 2,499.00", "Total Amount: Rs. 2,499.00"], "COURSERA", "2026-12-06", 249900, "education", "INR", {}),
        ("ux_08_ikea_shop", "clean", "png", ["IKEA INDIA", "Invoice: IKA-2093", "Date: 2026-12-11", "Desk Lamp: Rs. 1,499.00", "Total Due: Rs. 1,499.00"], "IKEA INDIA", "2026-12-11", 149900, "shopping", "INR", {}),
        ("ux_09_jiofiber_util", "clean", "png", ["JIOFIBER BROADBAND", "Bill No: JFB-902", "Date: 2026-12-03", "Plan Charge: Rs. 999.00", "GST 18%: Rs. 179.82", "Net Payable: Rs. 1,178.82"], "JIOFIBER BROADBAND", "2026-12-03", 117882, "utilities", "INR", {}),
        ("ux_10_rotated_180", "degraded", "png", ["RAPIDO BIKE TAXI", "Trip ID: RPD-54", "Date: 2026-12-16", "Grand Total: Rs. 145.00"], "RAPIDO BIKE TAXI", "2026-12-16", 14500, "travel", "INR", {"rotate_deg": 180}),
        ("ux_11_blurred_food", "degraded", "png", ["HALDIRAMS SWEETS", "Bill No: HLD-401", "Date: 2026-12-17", "Grand Total: Rs. 620.00"], "HALDIRAMS SWEETS", "2026-12-17", 62000, "food", "INR", {"blur": 1.1}),
        ("ux_12_low_contrast_groc", "degraded", "png", ["MORE SUPERMARKET", "Inv: MOR-882", "Date: 2026-12-18", "Grand Total: Rs. 835.50"], "MORE SUPERMARKET", "2026-12-18", 83550, "groceries", "INR", {"low_contrast": True}),
        ("ux_13_eur_foreign", "ambiguous", "png", ["EU CLOUD HOST", "Date: 2026-12-10", "Grand Total: €19.00"], "EU CLOUD HOST", "2026-12-10", None, "other", "EUR", {}),
        ("ux_14_multitotal_gst", "ambiguous", "png", ["METRO WHOLESALE", "Date: 2026-12-12", "Total Amount: Rs. 1,100.00", "Grand Total: Rs. 1,298.00"], "METRO WHOLESALE", "2026-12-12", 129800, "travel", "INR", {}),
    ]

    records: list[dict[str, object]] = []
    for rid, bucket, ext, lines, merch, dt, amt, cat, cur, kw in specs:
        img = _render_layout(lines, **kw)
        fname = f"{rid}.{ext}"
        fmt = "JPEG" if ext == "jpg" else ("WEBP" if ext == "webp" else "PNG")
        img.save(str(FILES_DIR / fname), format=fmt)
        records.append(
            {
                "id": rid,
                "file": f"files/{fname}",
                "bucket": bucket,
                "expected_merchant": merch,
                "expected_date": dt,
                "expected_amount_paise": amt,
                "expected_category": cat,
                "expected_currency": cur,
            }
        )
    (OUT_DIR / "ground_truth.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    return records


if __name__ == "__main__":
    out = generate()
    print(f"Generated {len(out)} unseen receipt fixtures in {FILES_DIR}")
    sys.exit(0)
