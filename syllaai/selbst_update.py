"""Background work inside the running app.

1. self-update (macOS + Windows): a newer package `SyllaAI.zip` replaces the program code. Source: a package in the cloud (next to the
   data folder, `<data>/../SyllaAI-Paket/`, or config extra "update_zip") – or, if there is none, the latest GitHub
   release (checked every 6 h, SHA-256 verified; config extra "update_quelle": "aus" switches this off).
   The new code is staged and import-checked BEFORE it replaces the running version; a broken package is never
   installed. Only the code – launchd jobs / scheduled tasks are NOT touched (re-running the installer would). The
   app's watch thread then restarts with the new code. Windows: the scheduled hourly run is a separate process, so
   nothing is swapped while it is busy (run_in_progress); a folder Windows will not let go is tried again later.
2. runs inside the app (macOS, data folder in iCloud – no background jobs possible, Mac test 22.11.): while the app process is alive it does the hourly run (7:35–22:35) itself – the app context
   may open iCloud files, launchd jobs may not. The normal rules apply (lock, skip if another device ran < 45 min ago),
   so with a running Windows PC this does nothing.
The runs inside the app are macOS only; Windows and local folders use the background jobs of the installer.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

PKG = Path(__file__).parent              # .../code/syllaai
ZIP_PREFIX = "SyllaAI/"
GITHUB_REPO = "tiban-lux/mr-mackey"
ASSET = "SyllaAI.zip"
CHECK_HOURS = 6
_BAD: set[str] = set()                   # digests that failed the health check (not staged again in this process)
_OLD: set[str] = set()                   # digests of packages older than the installed version (logged once)
_gh = {"next": 0.0}                     # next GitHub check (time.time())


def in_cloud(data_dir: str | Path) -> bool:
    s = str(data_dir)
    return "/Library/Mobile Documents/" in s or "/Library/CloudStorage/" in s


def find_zip(cfg) -> Path | None:
    cands = []
    extra = (cfg.extra or {}) if cfg else {}
    if extra.get("update_zip"):
        cands.append(Path(extra["update_zip"]).expanduser())
    if cfg and cfg.data_dir:
        cands.append(Path(cfg.data_dir).parent / "SyllaAI-Paket" / "SyllaAI.zip")
    return next((c for c in cands if c.is_file()), None)


def _code_files_zip(z: zipfile.ZipFile) -> dict[str, bytes]:
    pre = ZIP_PREFIX + "syllaai/"
    return {n[len(pre):]: z.read(n) for n in z.namelist()
            if n.startswith(pre) and not n.endswith("/") and "__pycache__" not in n}


def _code_files_disk(base: Path) -> dict[str, bytes]:
    return {str(p.relative_to(base)).replace("\\", "/"): p.read_bytes() for p in base.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"}


def _digest(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for k in sorted(files):
        h.update(k.encode() + b"\0" + hashlib.sha256(files[k]).digest())
    return h.hexdigest()


def version_tuple(v: str) -> tuple:
    """'v0.4.0' -> (0, 4, 0); anything unreadable -> () (never counts as newer)."""
    import re
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else ()


def installed_version(base: Path = PKG) -> str:
    import re
    try:
        m = re.search(r'__version__\s*=\s*"([^"]+)"', (base / "__init__.py").read_text(encoding="utf-8"))
        return m.group(1) if m else ""
    except OSError:
        return ""


def _http_get(url: str, **kw):
    import requests
    return requests.get(url, timeout=30, headers={"User-Agent": "mr-mackey-updater",
                                                  "Accept": "application/vnd.github+json"}, **kw)


def fetch_github(current: str, cache: Path, log=print, get=None) -> Path | None:
    """Latest GitHub release newer than `current` -> downloaded, SHA-256-verified zip (or None).
    No network / no release / anything odd -> None; the next check tries again."""
    get = get or _http_get
    try:
        r = get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest")
        if r.status_code != 200:
            return None
        rel = r.json()
        tag = rel.get("tag_name") or ""
        if not version_tuple(tag) or version_tuple(tag) <= version_tuple(current):
            return None
        assets = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets") or []}
        if not assets.get(ASSET) or not assets.get(ASSET + ".sha256"):
            return None
        want = get(assets[ASSET + ".sha256"]).text.split()[0].strip().lower()
        data = get(assets[ASSET]).content
    except Exception as e:                 # offline, DNS, timeout, bad JSON – never take the app down
        log("Update-Prüfung (GitHub): " + repr(e)[:160])
        return None
    if hashlib.sha256(data).hexdigest() != want:
        log(f"Update {tag}: Prüfsumme stimmt nicht – nicht installiert.")
        return None
    cache.mkdir(parents=True, exist_ok=True)
    out = cache / ASSET
    tmp = cache / (ASSET + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(out)
    return out


def healthy(stage: Path) -> str | None:
    """None = the staged code can be imported by this Python; otherwise the error text (issue #7: check before swap)."""
    import subprocess
    code = ("import importlib.util as u, sys; p = sys.argv[1]; "
            "s = u.spec_from_file_location('syllaai', p + '/__init__.py', submodule_search_locations=[p]); "
            "m = u.module_from_spec(s); sys.modules['syllaai'] = m; s.loader.exec_module(m); "
            "import syllaai.__main__, syllaai.app")
    try:
        r = subprocess.run([sys.executable, "-B", "-c", code, str(stage)], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return repr(e)[:200]
    return None if r.returncode == 0 else (r.stderr or "import failed").strip()[-300:]


def check_and_install(cfg, base: Path = PKG, log=print, force: bool = False, cache: Path | None = None, get=None) -> bool:
    """True = new code installed (caller restarts). Never half-installs: new folder first, check, then swap."""
    zp = find_zip(cfg)
    if not zp:                              # no package in the cloud -> GitHub releases (rate-limited to every 6 h)
        if ((cfg.extra or {}) if cfg else {}).get("update_quelle") == "aus":
            return False
        if not force and time.time() < _gh["next"]:
            return False
        _gh["next"] = time.time() + CHECK_HOURS * 3600
        if cache is None:
            from .config import CONFIG_DIR
            cache = CONFIG_DIR / "update"
        zp = fetch_github(installed_version(base), cache, log=log, get=get)
        if not zp:
            return False
    try:
        with zipfile.ZipFile(zp) as z:
            if z.testzip() is not None:
                return False
            new = _code_files_zip(z)
            req = z.read(ZIP_PREFIX + "requirements.txt") if ZIP_PREFIX + "requirements.txt" in z.namelist() else None
    except (OSError, zipfile.BadZipFile, KeyError):
        return False                       # still syncing / damaged -> try again later
    if "__main__.py" not in new or "app.py" not in new:
        return False
    dig = _digest(new)
    if dig == _digest(_code_files_disk(base)) or dig in _BAD:
        return False
    import re
    m = re.search(r'__version__\s*=\s*"([^"]+)"', new.get("__init__.py", b"").decode("utf-8", "replace"))
    v_new, v_here = version_tuple(m.group(1) if m else ""), version_tuple(installed_version(base))
    if v_new and v_here and v_new < v_here:
        # a package that is OLDER than this device (the cloud package was not renewed yet, another device is behind)
        # must not take the device back – it would also lose features the update itself needs. Same version = install.
        if dig not in _OLD:
            _OLD.add(dig)
            log(f"Update: Paket {zp} ist älter ({m.group(1)}) als die installierte Version ({installed_version(base)}) – nicht installiert.")
        return False
    stage = base.with_name(base.name + ".neu")
    old = base.with_name(base.name + ".alt")
    shutil.rmtree(stage, ignore_errors=True)
    for rel, data in new.items():
        f = stage / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    req_old = base.parent / "requirements.txt"
    if req is not None and (not req_old.is_file() or req_old.read_bytes() != req):
        import subprocess
        tmp = base.parent / "requirements.neu.txt"
        tmp.write_bytes(req)
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "-r", str(tmp)], capture_output=True, text=True)
        if r.returncode != 0:              # packages missing -> keep the old version running
            log("Update: Pakete konnten nicht installiert werden – alte Version bleibt. " + (r.stderr or "")[-200:])
            shutil.rmtree(stage, ignore_errors=True)
            return False
        tmp.replace(req_old)
    err = healthy(stage)
    if err:                                # broken package -> the running version stays
        _BAD.add(dig)
        log("Update: neue Version startet nicht – alte Version bleibt. " + err)
        shutil.rmtree(stage, ignore_errors=True)
        return False
    shutil.rmtree(old, ignore_errors=True)
    try:
        base.replace(old)
    except OSError as e:                   # Windows: a file of the old version is still open -> the next check tries again
        log("Update: Programmordner ist gerade in Benutzung – später noch einmal. " + repr(e)[:160])
        shutil.rmtree(stage, ignore_errors=True)
        return False
    try:
        stage.replace(base)
    except OSError as e:                   # never leave the device without a program: put the old version back
        old.replace(base)
        log("Update: neue Version konnte nicht eingesetzt werden – alte Version bleibt. " + repr(e)[:160])
        shutil.rmtree(stage, ignore_errors=True)
        return False
    shutil.rmtree(old, ignore_errors=True)
    log(f"Update installiert aus {zp} ({datetime.now():%H:%M})")
    return True


def run_in_progress(store) -> bool:
    """Is ANOTHER process on this computer in the middle of a run (Windows: the scheduled hourly run)? Its modules are
    imported step by step – swapping the code under it would mix two versions."""
    from .__main__ import is_this_device, pid_alive
    from .storage import read_json
    cur = read_json(store.system("lock.json"), None)
    return bool(cur) and is_this_device(cur) and cur.get("pid") != os.getpid() and pid_alive(cur.get("pid"))


RETRY_MIN = 10


def should_run(now: datetime, done: str | None, retry_at: datetime | None) -> bool:
    """Hourly run at :35 (07–22 h); after an offline attempt a retry is due at retry_at (issue #2)."""
    if not 7 <= now.hour <= 22:
        return False
    if retry_at is not None:
        return now >= retry_at
    return now.minute >= 35 and now.strftime("%Y-%m-%d %H") != done


def start(store, cfg, run_state: dict, log=print) -> None:
    """Background threads inside the app: self-update on macOS + Windows, hourly runs on a Mac with a cloud folder."""
    if sys.platform not in ("darwin", "win32") or not cfg:
        return

    def updater():
        while True:
            try:
                if not run_state.get("laeuft") and not run_in_progress(store):
                    check_and_install(cfg, log=log)        # app watch thread notices the new code and restarts
            except Exception as e:                        # never take the app down
                log("Update-Prüfung: " + repr(e)[:200])
            time.sleep(600)

    threading.Thread(target=updater, daemon=True).start()

    rolle = (cfg.extra or {}).get("rolle", "haupt")
    if sys.platform != "darwin" or rolle == "zweit" or not in_cloud(cfg.data_dir):
        return                             # local folder: launchd does the runs

    def runner():
        done, retry_at = None, None
        while True:
            now = datetime.now()
            if should_run(now, done, retry_at) and not run_state.get("laeuft"):
                done, retry_at = now.strftime("%Y-%m-%d %H"), None
                run_state["laeuft"] = True
                try:
                    from .__main__ import full_run
                    rep = full_run(cfg, store, log=lambda *a: None)    # lock + "another device ran < 45 min ago" apply
                    if rep.get("offline"):                            # no network: try again in 10 minutes
                        retry_at = now + timedelta(minutes=RETRY_MIN)
                except Exception as e:
                    log("Lauf in der App: " + repr(e)[:200])
                finally:
                    run_state["laeuft"] = False
            time.sleep(60)

    threading.Thread(target=runner, daemon=True).start()
