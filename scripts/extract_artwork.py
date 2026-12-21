"""Extract card artwork from a print-ready PDF and find the white boxes the app prints into.

Each PDF page is one card face with bleed and crop marks. The page is rendered at
300 DPI, cut to the Evolis bitmap size (1016x648 px) around the trim box, and
saved as JPEG. The large white rectangles (the areas left blank for the card
printer) are measured and printed as pixel boxes for template.json.

Run with the PDF tools as one-off dependencies, so the app does not need them:

    uv run --with pypdfium2 --with numpy python scripts/extract_artwork.py \\
        TIFF2027-accessCards-260926.pdf src/cardprint/assets/templates/tiff2027 \\
        aaa staff press partner guest industry affiliated \\
        back-industry back-press back-guest back-screenings back-all-areas
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageFilter

DPI = 300
CARD_LONG, CARD_SHORT = 1016, 648
PT_PER_PX = 72 / DPI


def render_face(page: pdfium.PdfPage) -> Image.Image:
    """The trim box at 300 DPI, padded with bleed to exactly 1016x648 (or 648x1016)."""
    left, bottom, right, top = page.get_trimbox()
    page_w, page_h = page.get_size()
    portrait = (top - bottom) > (right - left)
    want_w, want_h = (CARD_SHORT, CARD_LONG) if portrait else (CARD_LONG, CARD_SHORT)
    pad_x = (want_w * PT_PER_PX - (right - left)) / 2
    pad_y = (want_h * PT_PER_PX - (top - bottom)) / 2
    crop = (left - pad_x, bottom - pad_y, page_w - right - pad_x, page_h - top - pad_y)
    img = page.render(scale=DPI / 72, crop=crop).to_pil().convert("RGB")
    if img.size != (want_w, want_h):  # rounding: at most a pixel
        img = img.resize((want_w, want_h), Image.LANCZOS)
    return img


def white_boxes(img: Image.Image, min_side: int = 60) -> list[list[int]]:
    """Solid white rectangles at least min_side px across, top to bottom: [x0, y0, x1, y1]."""
    white = Image.fromarray(((np.asarray(img) >= 245).all(axis=2) * 255).astype(np.uint8))
    k = 31  # erode: text, lines and small white shapes disappear, big boxes stay
    solid = np.asarray(white.filter(ImageFilter.MinFilter(k))) > 0
    boxes = []
    rows = np.flatnonzero(solid.any(axis=1))
    if rows.size == 0:
        return boxes
    # split into vertical runs of rows, then take each run's column extent
    breaks = np.flatnonzero(np.diff(rows) > 1)
    for run in np.split(rows, breaks + 1):
        cols = np.flatnonzero(solid[run].any(axis=0))
        r = k // 2  # undo the erosion
        box = [int(cols[0]) - r, int(run[0]) - r, int(cols[-1]) + r + 1, int(run[-1]) + r + 1]
        if box[2] - box[0] >= min_side and box[3] - box[1] >= min_side:
            boxes.append(box)
    return boxes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf")
    ap.add_argument("out_dir")
    ap.add_argument("names", nargs="+", help="output file name (without .jpg) for each page, in order")
    args = ap.parse_args(argv)

    pdf = pdfium.PdfDocument(args.pdf)
    if len(pdf) != len(args.names):
        ap.error(f"the PDF has {len(pdf)} pages but {len(args.names)} names were given")
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = {}
    for page, name in zip(pdf, args.names):
        img = render_face(page)
        img.save(out / f"{name}.jpg", quality=88, dpi=(DPI, DPI), optimize=True)
        report[name] = {"size": list(img.size), "white_boxes": white_boxes(img)}
    json.dump(report, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
