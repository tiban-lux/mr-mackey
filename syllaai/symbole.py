"""Logo and app icon.

Default: the drawing assets/logo.svg and the icon files built from it (icon.png, icon.ico – see logo_bauen.py).

Own logo (this device only): a file `logo.svg` or `logo.png` in the local config folder (~/.syllaai) replaces the
logo in the app and the app icon. It never leaves the device – the config folder is not synced and not part of a
package. In an SVG, the element `class="hemd" fill="#rrggbb"` is recoloured with the accent colour (optional).

Installed icon: the installer puts the icon on the Desktop shortcut (Windows) or into the app bundle (macOS). A
self-update replaces only the program code, and an own logo is not known to the installer at all – so `sync()` runs at
every app start and installs the icon that belongs to this device when it differs from the one installed last.
Best effort: a failure is logged and never stops the app.
"""
from __future__ import annotations

import base64
import hashlib
import io
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"
MAC_APPS = ("SyllaAI.app", "Mr. Mackey.app")      # real bundle + Spotlight launcher (see install_mac.sh)
TILE = "#131317"          # --panel-2 of the dashboard
EDGE = "#26262d"          # --line-2
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
_UNSAFE = re.compile(r"<\s*script|\son\w+\s*=|javascript:|<\s*foreignObject", re.I)


def _cfg_dir(cfg_dir: Path | None) -> Path:
    if cfg_dir is None:
        from .config import CONFIG_DIR
        return CONFIG_DIR
    return cfg_dir


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------- which logo -----------------------------------------------------------------------------------------

def custom(cfg_dir: Path | None = None) -> Path | None:
    """The user's own logo file on this device, if there is a usable one."""
    d = _cfg_dir(cfg_dir)
    for name in ("logo.svg", "logo.png"):
        p = d / name
        try:
            if not p.is_file() or not 0 < p.stat().st_size <= 2_000_000:
                continue
            if p.suffix == ".svg":
                s = p.read_text(encoding="utf-8")
                if "<svg" not in s or _UNSAFE.search(s):       # goes into the page as markup: drawing only, no code
                    continue
            return p
        except (OSError, UnicodeDecodeError):
            continue
    return None


def markup(cfg_dir: Path | None = None) -> str:
    """Logo for the page: inline SVG (own or default drawing) or an <img> for an own PNG."""
    p = custom(cfg_dir)
    try:
        if p and p.suffix == ".png":
            return '<img alt="" src="data:image/png;base64,' + base64.b64encode(p.read_bytes()).decode("ascii") + '">'
        svg = (p or ASSETS / "logo.svg").read_text(encoding="utf-8")
        return " ".join(svg[svg.index("<svg"):].split())
    except (OSError, ValueError):
        return ""


# ---------- drawing -> icon files ------------------------------------------------------------------------------

def _bust(src: Path, px: int):
    from PIL import Image
    if src.suffix == ".png":
        return Image.open(src).convert("RGBA").resize((px, px), Image.LANCZOS)
    try:
        import pymupdf as fitz
    except ImportError:              # PyMuPDF before 1.24.3
        import fitz
    doc = fitz.open(stream=src.read_bytes(), filetype="svg")
    page = doc[0]
    pix = page.get_pixmap(matrix=fitz.Matrix(px / page.rect.width, px / page.rect.height), alpha=True)
    return Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGBA")


def render(src: Path, size: int = 1024):
    """The app icon: the drawing on the dark rounded tile of the dashboard."""
    from PIL import Image, ImageDraw
    ss = 4 if size <= 512 else 2                     # supersampling for a clean rounded edge
    big = size * ss
    tile = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    r = int(big * 0.225)
    ImageDraw.Draw(tile).rounded_rectangle([0, 0, big - 1, big - 1], radius=r, fill=TILE, outline=EDGE, width=max(1, big // 128))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=r, fill=255)
    b = _bust(src, int(big * 0.95))
    layer = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    layer.paste(b, ((big - b.width) // 2, big - b.height), b)      # centred, standing on the bottom edge
    tile = Image.alpha_composite(tile, Image.composite(layer, Image.new("RGBA", (big, big), (0, 0, 0, 0)), mask))
    return tile.resize((size, size), Image.LANCZOS)


def write_icons(src: Path, png: Path, ico: Path) -> None:
    img = render(src)
    img.save(png, optimize=True)
    img.save(ico, sizes=[(s, s) for s in ICO_SIZES])


def icon_file(name: str, cfg_dir: Path | None = None) -> Path:
    """icon.png / icon.ico of this device: built from the own logo when there is one, else the shipped file.
    The built files are cached in the config folder and rebuilt when the own logo changes."""
    d = _cfg_dir(cfg_dir)
    p = custom(d)
    if p:
        try:
            png, ico, marker = d / "logo_icon.png", d / "logo_icon.ico", d / "logo_icon.sha256"
            sha = _sha(p)
            if not (png.is_file() and ico.is_file() and marker.is_file()
                    and marker.read_text(encoding="utf-8").strip() == sha):
                write_icons(p, png, ico)
                marker.write_text(sha, encoding="utf-8")
            return ico if name.endswith(".ico") else png
        except Exception:            # unreadable drawing, Pillow missing … -> the shipped icon
            pass
    return ASSETS / name


# ---------- installed icon -------------------------------------------------------------------------------------

def due(source: Path, marker: Path) -> bool:
    """True = this icon file was not installed yet (marker = hash of the icon installed last)."""
    try:
        return marker.read_text(encoding="utf-8").strip() != _sha(source)
    except OSError:
        return source.is_file()


def _windows(cfg_dir: Path) -> bool:
    src, dst = icon_file("icon.ico", cfg_dir), cfg_dir / "syllaai.ico"     # the Desktop shortcut points at this file
    if not src.is_file() or (dst.is_file() and dst.read_bytes() == src.read_bytes()):
        return False
    shutil.copyfile(src, dst)
    try:                                                        # tell Explorer that icons changed (otherwise: cached)
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)      # SHCNE_ASSOCCHANGED
    except Exception:
        pass
    return True


def _mac(cfg_dir: Path, apps_dir: Path) -> bool:
    src, marker = icon_file("icon.png", cfg_dir), cfg_dir / "symbol.sha256"
    bundles = [apps_dir / a for a in MAC_APPS if (apps_dir / a / "Contents" / "Resources").is_dir()]
    if not bundles or not due(src, marker):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "SyllaAI.iconset"
        iconset.mkdir()
        for s in (16, 32, 64, 128, 256, 512):
            subprocess.run(["sips", "-z", str(s), str(s), str(src), "--out", str(iconset / f"icon_{s}x{s}.png")],
                           capture_output=True, timeout=60, check=True)
        icns = Path(tmp) / "applet.icns"
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)], capture_output=True, timeout=60, check=True)
        for b in bundles:
            shutil.copyfile(icns, b / "Contents" / "Resources" / "applet.icns")
            b.touch()                                           # Finder reads the icon again
    marker.write_text(_sha(src), encoding="utf-8")
    return True


def sync(log=print, cfg_dir: Path | None = None) -> bool:
    """True = the installed icon was replaced."""
    cfg_dir = _cfg_dir(cfg_dir)
    try:
        if sys.platform == "win32":
            done = _windows(cfg_dir)
        elif sys.platform == "darwin":
            done = _mac(cfg_dir, Path.home() / "Applications")
        else:
            return False
    except Exception as e:
        log("App-Symbol nicht aktualisiert: " + repr(e)[:200])
        return False
    if done:
        log("App-Symbol aktualisiert")
    return done
