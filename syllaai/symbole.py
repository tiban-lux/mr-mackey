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
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"
MAC_APP = "Mr. Mackey.app"       # the app (install_mac.sh)
MAC_APP_ALT = "SyllaAI.app"      # its name up to 0.8.2; "Mr. Mackey.app" was then only a launcher that opened it
MAC_APPS = (MAC_APP, MAC_APP_ALT)
MAC_START = "SYLLAAI_START"      # set by the app "Mr. Mackey.app" for the program it starts (value: MAC_START_WERT)
MAC_START_WERT = "mackey"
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


def _mac_plist_heilen(bundle: Path) -> bool:
    """Repair for 0.8.0: that version removed CFBundleIconName from the applet's Info.plist to show our icon. The file is
    part of the app's signature – macOS (privacy protection, TCC) then refused the app its files in iCloud Drive,
    Documents and Desktop about an hour later ("Operation not permitted"). An applet compiled again under the same
    name has byte for byte the original Info.plist (and the same signature hash): put that file back.
    True = the file was repaired."""
    import plistlib
    p = bundle / "Contents" / "Info.plist"
    try:
        with open(p, "rb") as f:
            info = plistlib.load(f)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False
    if "CFBundleIconName" in info or info.get("CFBundleIconFile") != "applet":
        return False                                    # untouched, or not an osacompile applet
    with tempfile.TemporaryDirectory() as tmp:
        fresh = Path(tmp) / bundle.name
        try:
            subprocess.run(["osacompile", "-o", str(fresh), "-e", "return"], capture_output=True, timeout=60, check=True)
            with open(fresh / "Contents" / "Info.plist", "rb") as f:
                if "CFBundleIconName" not in plistlib.load(f):
                    return False
            shutil.copyfile(fresh / "Contents" / "Info.plist", p)
        except (OSError, subprocess.SubprocessError, ValueError):
            return False
    return True


MAC_ICON_JS = ("ObjC.import('AppKit');function run(a){var i=$.NSImage.alloc.initWithContentsOfFile(a[0]);"
               "return i.isNil()?'kein Bild':String($.NSWorkspace.sharedWorkspace.setIconForFileOptions(i,a[1],0))}")
MAC_ICON_V = "icon3"       # marker suffix: how the icon is installed (2 = Finder icon of the bundle, signature untouched;
                           # 3 = the Desktop link is made again, so Finder drops the picture it remembered for it)
MAC_LINKS = ("Mr. Mackey",)     # Desktop links the installer makes (install_mac.sh)


def _mac_icon(bundle: Path, png: Path) -> bool:
    """Give the bundle our icon the way Finder's "Get Info → paste" does (a custom icon next to the app, not inside its
    signed files). It wins over the script icon Apple puts into every applet – in Finder, on the Desktop, in Spotlight."""
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", MAC_ICON_JS, str(png), str(bundle)],
                           capture_output=True, text=True, timeout=60)
        return r.returncode == 0 and "true" in (r.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


def _mac_links(desktop: Path, bundles: list) -> int:
    """Make our Desktop link again. Finder remembers the picture of a link and does not look again when the icon of
    the app behind it changes – users kept seeing the icon of an older version on the Desktop while the app itself
    was current. A new link is a new file for Finder. Only a link that points at one of our bundles is touched."""
    n = 0
    for name in MAC_LINKS:
        link = desktop / name
        try:
            if not link.is_symlink():
                continue
            target = os.readlink(link)
            if Path(target) not in bundles:
                continue
            link.unlink()
            os.symlink(target, link)
            n += 1
        except OSError:                   # no access to the Desktop folder (privacy protection) -> the link stays as it is
            continue
    return n


def mac_applet_script(cfg_dir: Path) -> str:
    """The one line the app "Mr. Mackey.app" runs (the same text as in install_mac.sh)."""
    return f"do shell script \"{MAC_START}={MAC_START_WERT} '{cfg_dir}/bin/syllaai' app > /dev/null 2>&1 &\""


def _mac_script_hat(bundle: Path, text: str) -> bool:
    """True = the applet's compiled script contains this text (it is stored there as UTF-16)."""
    try:
        b = (bundle / "Contents" / "Resources" / "Scripts" / "main.scpt").read_bytes()
    except OSError:
        return False
    return any(text.encode(enc) in b for enc in ("utf-16-be", "utf-16-le", "utf-8"))


def _mac_umzug(cfg_dir: Path, apps_dir: Path, desktop: Path | None = None, alt_frei: bool = False, log=None) -> bool:
    """One app instead of two. Up to 0.8.2 the app was "SyllaAI.app" and "Mr. Mackey.app" only opened it: two names in
    Spotlight, and the one users look for was the slow detour. Now "Mr. Mackey.app" starts the program itself.

    Two steps, because macOS (privacy protection) ties the access to iCloud Drive / Documents to the app a program
    was started from:
    1. Build the new "Mr. Mackey.app" in place of the launcher and point the Desktop link at it.
    2. Remove "SyllaAI.app" – only when this program was NOT started from it (alt_frei). A running program whose app
       has vanished from the disk could lose its files the way 0.8.0 did.
    No file inside an existing app is edited. True = something changed."""
    neu, alt = apps_dir / MAC_APP, apps_dir / MAC_APP_ALT
    if not (alt / "Contents" / "MacOS" / "applet").is_file() or not (cfg_dir / "bin" / "syllaai").is_file():
        return False                                        # no old app (fresh install, or done), or not our install
    if "'" in str(cfg_dir) or '"' in str(cfg_dir) or "\\" in str(cfg_dir):
        return False                                        # such a path cannot be written into the script safely
    changed = False
    if not _mac_script_hat(neu, MAC_START):
        if neu.exists() and not _mac_script_hat(neu, MAC_APP_ALT):
            return False                                    # something else with this name: not ours, never replaced
        tmpdir = apps_dir / ".mr-mackey-neu"                # same disk: the finished app is moved in one step
        tmp = tmpdir / MAC_APP                              # built under its final name: osacompile writes the
        shutil.rmtree(tmpdir, ignore_errors=True)           # file name into the app's name and signature
        try:
            tmpdir.mkdir(parents=True)
            subprocess.run(["osacompile", "-o", str(tmp), "-e", mac_applet_script(cfg_dir)],
                           capture_output=True, timeout=60, check=True)
            if not _mac_script_hat(tmp, MAC_START):
                raise OSError("script not in the new app")
            shutil.rmtree(neu, ignore_errors=True)
            os.rename(tmp, neu)
            shutil.rmtree(tmpdir, ignore_errors=True)
        except (OSError, subprocess.SubprocessError) as e:
            shutil.rmtree(tmpdir, ignore_errors=True)
            if log:
                log("App: Mr. Mackey.app konnte nicht gebaut werden: " + repr(e)[:160])
            return False
        try:
            (cfg_dir / "symbol.sha256").unlink()            # the new app has no icon yet
        except OSError:
            pass
        changed = True
        if log:
            log("App: Mr. Mackey.app startet das Programm jetzt selbst")
    if desktop is not None:
        for name in MAC_LINKS:
            link = desktop / name
            try:
                if link.is_symlink() and Path(os.readlink(link)) == alt:
                    link.unlink()
                    os.symlink(str(neu), link)
                    changed = True
            except OSError:                                 # no access to the Desktop folder: the link stays
                pass
    if alt_frei and _mac_script_hat(neu, MAC_START):
        shutil.rmtree(alt, ignore_errors=True)
        if not alt.exists():
            changed = True
            if log:
                log("App: altes SyllaAI.app entfernt")
    return changed


def _mac(cfg_dir: Path, apps_dir: Path, desktop: Path | None = None, log=None) -> bool:
    src, marker = icon_file("icon.png", cfg_dir), cfg_dir / "symbol.sha256"
    bundles = [apps_dir / a for a in MAC_APPS if (apps_dir / a / "Contents" / "Resources").is_dir()]
    healed = [b for b in bundles if _mac_plist_heilen(b)]
    want = _sha(src) + ":" + MAC_ICON_V if src.is_file() else ""
    try:
        have = marker.read_text(encoding="utf-8").strip()
    except OSError:
        have = ""
    if not bundles or not want or have == want:
        return bool(healed)
    ok = [_mac_icon(b, src) for b in bundles]
    if all(ok):
        if desktop is not None:
            _mac_links(desktop, bundles)
        marker.write_text(want, encoding="utf-8")
    elif log:                             # tried again at the next start; the line says why the old icon is still there
        log("App-Symbol: konnte nicht gesetzt werden für " + ", ".join(b.name for b, o in zip(bundles, ok) if not o))
    return any(ok) or bool(healed)


def sync(log=print, cfg_dir: Path | None = None, service: bool = False) -> bool:
    """True = the installed icon was replaced. service = started by the background service, not from an app."""
    cfg_dir = _cfg_dir(cfg_dir)
    try:
        if sys.platform == "win32":
            done = _windows(cfg_dir)
        elif sys.platform == "darwin":
            apps, desk = Path.home() / "Applications", Path.home() / "Desktop"
            try:
                _mac_umzug(cfg_dir, apps, desk, service or os.environ.get(MAC_START) == MAC_START_WERT, log)
            except Exception as e:
                log("App-Umzug: " + repr(e)[:200])
            done = _mac(cfg_dir, apps, desk, log)
        else:
            return False
    except Exception as e:
        log("App-Symbol nicht aktualisiert: " + repr(e)[:200])
        return False
    if done:
        log("App-Symbol aktualisiert")
    return done
