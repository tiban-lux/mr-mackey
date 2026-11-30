"""Build the app icons from the one source drawing syllaai/assets/logo.svg.

    python logo_bauen.py        -> syllaai/assets/icon.png (1024 px) + icon.ico (16-256 px)

The drawing is glasses and a tie (transparent); the app icon puts it on the dark rounded tile of the dashboard.
Inside the app the same SVG is used directly and its tie follows the chosen accent colour (see _body.html).
Needs PyMuPDF (already a requirement) and Pillow (comes with python-pptx). The drawing code lives in
syllaai/symbole.py – the app uses the same code for a user's own logo.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from syllaai import symbole  # noqa: E402

if __name__ == "__main__":
    a = symbole.ASSETS
    symbole.write_icons(a / "logo.svg", a / "icon.png", a / "icon.ico")
    print("icon.png 1024 px + icon.ico 16-256 px")
