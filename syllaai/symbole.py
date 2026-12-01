"""Logo and app icon.

Default: the drawing assets/logo.svg and the icon files built from it (icon.png, icon.ico – see logo_bauen.py).

Own logo (this device only): a file `logo.svg` or `logo.png` in the local config folder (~/.syllaai) replaces the
logo in the app and the app icon. It never leaves the device – the config folder is not synced and not part of a
package. In an SVG, the element `class="hemd" fill="#rrggbb"` is recoloured with the accent colour (optional).
In a PNG the shirt is found by its colour (the one strong colour in the lower part of the picture): the page shows it
in the accent colour, the app icon in the default red. A picture without such a shirt stays as it is.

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
SHIRT = "#e0262f"         # shirt of the app icon = default accent of the dashboard
PAGE_PX = 256             # own PNG inside the page (shown at 34 px, tab icon 128 px)
ICON_V = "2"              # raise when the icon drawing changes: cached icons of an own logo are rebuilt
_PNG_CACHE: dict = {}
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


def _b64(img) -> str:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def shirt(img):
    """Find the shirt of a picture by its colour. Returns (base, mask) or None.
    base = the picture with the shirt in neutral light/shade (white = the plain shirt colour),
    mask = where the shirt is (L). `base x colour` inside the mask gives the shirt in any colour, folds kept."""
    from PIL import Image, ImageChops
    img = img.convert("RGBA")
    w, h = img.size
    a = img.getchannel("A")
    hh, ss, vv = img.convert("RGB").convert("HSV").split()
    box = (0, int(h * 0.65), w, h)                                      # a shirt sits at the bottom
    opaque = a.crop(box).point(lambda x: 255 if x > 128 else 0)
    strong = ImageChops.multiply(opaque, ss.crop(box).point(lambda x: 255 if x > 110 else 0))
    n_opaque = opaque.histogram()[255]
    hist = hh.crop(box).histogram(strong)
    win = 20                                                            # of 256 = about +-28 degrees of hue
    sums = [sum(hist[(i + d) % 256] for d in range(-win, win + 1)) for i in range(256)]
    h0 = max(range(256), key=sums.__getitem__)
    if n_opaque == 0 or sums[h0] < 0.15 * n_opaque:
        return None
    near = [255 if min((i - h0) % 256, (h0 - i) % 256) <= win else 0 for i in range(256)]
    mask = ImageChops.multiply(hh.point(near), ss.point(lambda x: 255 if x > 40 else 0))
    mask = ImageChops.multiply(mask, a.point(lambda x: 255 if x > 0 else 0))
    vh = vv.histogram(mask)
    total, run, ref = sum(vh), 0, 255
    for i, c in enumerate(vh):                                          # brightness of the plain shirt (90th percentile)
        run += c
        if run >= 0.9 * total:
            ref = max(i, 1)
            break
    shade = vv.point([min(255, round(i * 255 / ref)) for i in range(256)])
    base = Image.composite(Image.merge("RGB", (shade, shade, shade)), img.convert("RGB"), mask)
    base.putalpha(a)
    return base, mask


def recolour(img, colour: str = SHIRT):
    """The picture with its shirt in `colour` (unchanged when no shirt is found)."""
    from PIL import Image, ImageChops
    img = img.convert("RGBA")
    found = shirt(img)
    if not found:
        return img
    base, mask = found
    rgb = base.convert("RGB")
    out = Image.composite(ImageChops.multiply(rgb, Image.new("RGB", rgb.size, colour)), rgb, mask)
    out.putalpha(base.getchannel("A"))
    return out


def _png_markup(p: Path) -> str:
    """<img> for an own PNG; with a shirt: picture + a layer in the accent colour, cut to the shirt (see _head.html)."""
    st = p.stat()
    key = (str(p), st.st_mtime_ns, st.st_size)
    if key not in _PNG_CACHE:
        from PIL import Image
        _PNG_CACHE.clear()
        img = Image.open(p).convert("RGBA")
        img.thumbnail((PAGE_PX, PAGE_PX), Image.LANCZOS)
        found = shirt(img)
        if found:
            base, mask = found
            cut = Image.new("RGBA", mask.size, (255, 255, 255, 0))
            cut.putalpha(mask)
            m = _b64(cut)
            _PNG_CACHE[key] = ('<span class="pngl"><img alt="" src="' + _b64(base) + '"><i data-m="' + m + '" style="'
                               "-webkit-mask-image:url(" + m + ");mask-image:url(" + m + ')"></i></span>')
        else:
            _PNG_CACHE[key] = '<img alt="" src="' + _b64(img) + '">'
    return _PNG_CACHE[key]


def markup(cfg_dir: Path | None = None) -> str:
    """Logo for the page: inline SVG (own or default drawing) or an <img> for an own PNG."""
    p = custom(cfg_dir)
    try:
        if p and p.suffix == ".png":
            try:
                return _png_markup(p)
            except ImportError:      # no Pillow: the picture as it is
                return '<img alt="" src="data:image/png;base64,' + base64.b64encode(p.read_bytes()).decode("ascii") + '">'
        svg = (p or ASSETS / "logo.svg").read_text(encoding="utf-8")
        return " ".join(svg[svg.index("<svg"):].split())
    except (OSError, ValueError):
        return ""


# ---------- drawing -> icon files ------------------------------------------------------------------------------

def _bust(src: Path, px: int):
    from PIL import Image
    if src.suffix == ".png":
        return recolour(Image.open(src)).resize((px, px), Image.LANCZOS)      # app icon: shirt in the default red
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
            sha = _sha(p) + ":" + ICON_V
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


def _mac_plist(bundle: Path) -> bool:
    """An applet made by osacompile carries Apple's script icon in Assets.car and names it in Info.plist
    (CFBundleIconName). macOS prefers that entry over applet.icns – Finder, Dock and Spotlight showed the grey script
    icon whatever we copied into the bundle. Without the entry, applet.icns (CFBundleIconFile) is used.
    True = the entry was there and is removed."""
    import plistlib
    p = bundle / "Contents" / "Info.plist"
    try:
        with open(p, "rb") as f:
            info = plistlib.load(f)
        if "CFBundleIconName" not in info:
            return False
        del info["CFBundleIconName"]
        with open(p, "wb") as f:
            plistlib.dump(info, f)
        return True
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


def _mac_refresh(bundle: Path) -> None:
    """Tell macOS to read the bundle again (icons are cached by LaunchServices)."""
    bundle.touch()
    ls = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
    try:
        if Path(ls).exists():
            subprocess.run([ls, "-f", str(bundle)], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def _mac(cfg_dir: Path, apps_dir: Path) -> bool:
    src, marker = icon_file("icon.png", cfg_dir), cfg_dir / "symbol.sha256"
    bundles = [apps_dir / a for a in MAC_APPS if (apps_dir / a / "Contents" / "Resources").is_dir()]
    fixed = [b for b in bundles if _mac_plist(b)]           # also when the icon file itself is already installed
    for b in fixed:
        _mac_refresh(b)
    if not bundles or not due(src, marker):
        return bool(fixed)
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
            _mac_refresh(b)                                     # Finder reads the icon again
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
