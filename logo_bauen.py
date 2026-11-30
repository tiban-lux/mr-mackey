"""Build the app icons from the one source drawing syllaai/assets/logo.svg.

    python logo_bauen.py        -> syllaai/assets/icon.png (1024 px) + icon.ico (16-256 px)

The drawing is the bust alone (transparent); the app icon puts it on the dark rounded tile of the dashboard.
Inside the app the same SVG is used directly and its shirt follows the chosen accent colour (see _body.html).
Needs PyMuPDF (already a requirement) and Pillow (comes with python-pptx).
"""
from __future__ import annotations

import io
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "syllaai" / "assets"
SIZE = 1024
TILE = "#131317"          # --panel-2 of the dashboard
EDGE = "#26262d"          # --line-2


def bust(px: int):
    try:
        import pymupdf as fitz
    except ImportError:              # PyMuPDF before 1.24.3
        import fitz
    from PIL import Image
    doc = fitz.open(stream=(ASSETS / "logo.svg").read_bytes(), filetype="svg")
    pix = doc[0].get_pixmap(matrix=fitz.Matrix(px / 512, px / 512), alpha=True)
    return Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGBA")


def icon(size: int = SIZE):
    from PIL import Image, ImageDraw
    ss = 4                                           # supersampling for a clean rounded edge
    big = size * ss
    tile = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(tile)
    r = int(big * 0.225)
    d.rounded_rectangle([0, 0, big - 1, big - 1], radius=r, fill=TILE, outline=EDGE, width=max(1, big // 128))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=r, fill=255)
    b = bust(int(big * 0.95))
    layer = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    layer.paste(b, ((big - b.width) // 2, big - b.height), b)      # centred, standing on the bottom edge
    tile = Image.alpha_composite(tile, Image.composite(layer, Image.new("RGBA", (big, big), (0, 0, 0, 0)), mask))
    return tile.resize((size, size), Image.LANCZOS)


def main() -> None:
    img = icon()
    img.save(ASSETS / "icon.png", optimize=True)
    img.save(ASSETS / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    print(f"icon.png {img.size[0]} px + icon.ico 16-256 px")


if __name__ == "__main__":
    main()
