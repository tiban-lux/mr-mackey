"""Keep the installed app icon equal to the icon of the running version.

The installer puts the icon on the Desktop shortcut (Windows) or into the app bundle (macOS). A self-update replaces
only the program code, so a new icon would never arrive. `sync()` runs at every app start and repeats the installer's
icon step when – and only when – the icon of this version differs from the one last installed.
Best effort: a failure is logged and never stops the app.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"
MAC_APPS = ("SyllaAI.app", "Mr. Mackey.app")      # real bundle + Spotlight launcher (see install_mac.sh)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def due(source: Path, marker: Path) -> bool:
    """True = this icon file was not installed yet (marker = hash of the icon installed last)."""
    try:
        return marker.read_text(encoding="utf-8").strip() != _sha(source)
    except OSError:
        return source.is_file()


def _windows(cfg_dir: Path) -> bool:
    src, dst = ASSETS / "icon.ico", cfg_dir / "syllaai.ico"     # the Desktop shortcut points at this file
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
    src, marker = ASSETS / "icon.png", cfg_dir / "symbol.sha256"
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
    if cfg_dir is None:
        from .config import CONFIG_DIR
        cfg_dir = CONFIG_DIR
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
