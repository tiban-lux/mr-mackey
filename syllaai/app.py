"""Local program: `python -m syllaai app`.

Serves the dashboard on http://127.0.0.1:<port> (this computer only, never the network)
and saves learning progress straight into the SyllaAI folder (4_student/).

    GET  /                -> dashboard (built fresh on every load)
    GET  /api/fortschritt -> progress
    POST /api/antwort     -> {"karte": id, "ok": bool}  records one answer
"""
from __future__ import annotations

import json
import re
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from datetime import datetime

from . import dashboard, lernen
from .storage import Store, read_json, write_json

PORT = 8765
RUN_STATE = {"laeuft": False}
UI_JOBS: set = set()
CHECK_JOBS: dict = {}       # task_id -> None (running) | result
PAGE_SEEN = {"t": 0.0}      # last poll of an open SyllaAI window (pages poll /api/stand every 30 s)
ICONS = {"/favicon.ico": ("icon.ico", "image/x-icon"), "/icon.png": ("icon.png", "image/png"),
         "/logo.svg": ("logo.svg", "image/svg+xml")}


def make_handler(store: Store):
    lock = threading.Lock()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet console
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _guard(self, strict: bool) -> bool:
            """Only this computer's own dashboard may talk to the service.
            - Host must be 127.0.0.1/localhost (blocks DNS rebinding from websites)
            - strict (changes, opening files): header X-SyllaAI required – a foreign website cannot set it
              without a CORS preflight, which this server never allows."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            if host not in ("127.0.0.1", "localhost", "::1"):
                self._send(403, b"forbidden", "text/plain")
                return False
            if strict and self.headers.get("X-SyllaAI") != "1":
                self._send(403, b"forbidden", "text/plain")
                return False
            return True

        def _fail(self, e: Exception):
            import traceback
            from . import config as cfgmod
            try:
                with open(cfgmod.CONFIG_DIR / "app_fehler.log", "a", encoding="utf-8") as f:
                    f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {self.command} {self.path}\n{traceback.format_exc()}\n")
            except OSError:
                pass
            try:
                if self.path.startswith("/api/"):
                    self._json({"fehler": repr(e)[:300]}, 500)
                else:
                    msg = ("<!doctype html><meta charset=utf-8><title>Mr. Mackey</title><link rel=icon href=/favicon.ico>"
                           "<body style='font-family:system-ui;"
                           "background:#111;color:#eee;padding:40px'><h2>Mr. Mackey: page could not be built</h2>"
                           f"<p>{type(e).__name__}: {str(e)[:300]}</p><p>Details: ~/.syllaai/app_fehler.log · "
                           "Terminal: <code>syllaai status</code></p>")
                    self._send(500, msg.encode("utf-8"), "text/html; charset=utf-8")
            except Exception:
                pass

        def do_GET(self):
            from urllib.parse import urlparse
            route = urlparse(self.path).path
            if not self._guard(strict=route == "/oeffnen"):
                return
            try:
                self._get(route)
            except Exception as e:
                self._fail(e)

        def do_POST(self):
            if not self._guard(strict=True):
                return
            try:
                self._post()
            except Exception as e:
                self._fail(e)

        def _get(self, route: str):
            if route in ("/", "/index.html"):
                self._send(200, dashboard.page(store).encode("utf-8"), "text/html; charset=utf-8")
            elif route in ICONS:
                from . import symbole
                name, ctype = ICONS[route]
                f = dashboard.ASSETS / name if name == "logo.svg" else symbole.icon_file(name)   # own logo: own icon
                self._send(200, f.read_bytes(), ctype)
            elif route == "/api/fortschritt":
                self._json(lernen.progress(store))
            elif route == "/api/abgabe_check":
                from . import abgabe_check
                tid = int(re.sub(r"\D", "", self.path.split("task_id=")[-1]) or 0)
                if tid in CHECK_JOBS:
                    r = CHECK_JOBS[tid]
                    if r is not None:
                        CHECK_JOBS.pop(tid, None)
                    return self._json({"laeuft": r is None, "ergebnis": r})
                self._json({"laeuft": False, "ergebnis": abgabe_check.last(store, tid)})
            elif route == "/api/ui_status":
                lang = re.sub(r"[^a-z\-]", "", self.path.split("sprache=")[-1].lower())[:8]
                self._json({"fertig": store.system(f"ui_{lang}.json").exists(), "laeuft": lang in UI_JOBS})
            elif route == "/api/stand":
                import time as _t
                if self.headers.get("X-SyllaAI"):          # only the page's own fetch carries it
                    PAGE_SEEN["t"] = _t.time()
                last = read_json(store.system("letzter_lauf.json"), {}) or {}
                lage_p, done_p = store.system("lage.json"), store.student("erledigt.json")
                from . import einrichtung
                ks_p = store.system("ki_state.json")
                self._json({"ende": last.get("ende"), "laeuft": RUN_STATE["laeuft"] or einrichtung.lauf_aktiv(store), "code": CODE,
                            "ki": int(ks_p.stat().st_mtime) if ks_p.exists() else 0,          # the AI finished a step
                            "daten": int(lage_p.stat().st_mtime) if lage_p.exists() else 0,
                            "status": int(done_p.stat().st_mtime) if done_p.exists() else 0,   # ✓/✕ changed elsewhere
                            "fenster_vor": int(_t.time() - PAGE_SEEN["t"]) if PAGE_SEEN["t"] else None})
            elif route == "/oeffnen":
                # open one of the student's OWN files with the system app (PowerPoint, Word, Obsidian …) –
                # only paths inside the configured uni folder
                from urllib.parse import urlparse, parse_qs
                import os, subprocess, sys
                from . import config as cfgmod, ordner
                rel = (parse_qs(urlparse(self.path).query).get("pfad") or [""])[0]
                p = ordner.safe_path(cfgmod.load(), rel)
                if not p:
                    return self._json({"fehler": "Datei nicht gefunden"}, 404)
                if os.name == "nt":
                    os.startfile(str(p))
                else:
                    subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(p)])
                self._json({"ok": True})
            elif route == "/api/status":
                self._json(read_json(store.student("erledigt.json"), {}) or {})
            else:
                self._send(404, b"not found", "text/plain")

        def _post(self):
            from urllib.parse import urlparse
            route = urlparse(self.path).path
            if route == "/api/status":
                return self._status()
            if route == "/api/aktualisieren":
                return self._refresh()
            if route == "/api/ui_vorlage":
                return self._ui_translate()
            if route == "/api/abgabe_check":
                n = int(self.headers.get("Content-Length") or 0)
                d = json.loads(self.rfile.read(n) or b"{}")
                tid, rel = int(d.get("task_id") or 0), str(d.get("pfad") or "")
                if not tid or not rel or tid in CHECK_JOBS:
                    return self._json({"ok": True, "schon": True})
                CHECK_JOBS[tid] = None

                def job():
                    from . import abgabe_check, config as cfgmod
                    try:
                        CHECK_JOBS[tid] = abgabe_check.run(store, cfgmod.load(), tid, rel)
                    except Exception as e:
                        CHECK_JOBS[tid] = {"ok": False, "fehler": repr(e)[:200]}
                threading.Thread(target=job, daemon=True).start()
                return self._json({"ok": True})
            if route != "/api/antwort":
                return self._send(404, b"not found", "text/plain")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                d = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(d.get("karte"), str):
                    raise ValueError("karte fehlt")
                with lock:
                    rec = lernen.answer(store, d["karte"], bool(d.get("ok")))
                self._json({"karte": d["karte"], **rec})
            except Exception as e:
                self._json({"fehler": str(e)}, 400)

        def _ui_translate(self):
            """A UI language without built-in texts: Claude translates the English template once (background)."""
            n = int(self.headers.get("Content-Length") or 0)
            d = json.loads(self.rfile.read(n) or b"{}")
            lang = re.sub(r"[^a-z\-]", "", str(d.get("sprache", "")).lower())[:8]
            vorlage = d.get("vorlage") or {}
            if not lang or not isinstance(vorlage, dict) or lang in UI_JOBS:
                return self._json({"ok": True, "schon": True})
            UI_JOBS.add(lang)

            def job():
                try:
                    from . import ki
                    flat = {k: (x.get("fn") if "fn" in x else x.get("v")) for k, x in vorlage.items()}
                    out, _ = ki.call_claude(
                        f"Übersetze die Werte dieses JSON (Oberflächentexte einer Studien-App) ins {ki.LANG_NAME.get(lang, lang)} "
                        f"(Sprachcode {lang}). Gleiche Schlüssel und Struktur. Platzhalter wie {{0}}, {{1}} unverändert lassen. "
                        f"Kurz und natürlich wie in einer App. Arrays (z. B. Wochentage) gleich lang lassen.\n\n"
                        + json.dumps(flat, ensure_ascii=False),
                        {"type": "object"}, store.root, tools="", timeout=600)
                    tr = {}
                    for k, v in out.items():
                        src = vorlage.get(k)
                        if not isinstance(src, dict):
                            continue
                        if "fn" in src:
                            if isinstance(v, str) and all(f"{{{i}}}" in v for i in range(4) if f"{{{i}}}" in str(src["fn"])):
                                tr[k] = {"fn": v}
                            continue
                        orig = src.get("v")
                        if isinstance(orig, (list, dict)) and isinstance(v, str):     # model returned JSON as text
                            try:
                                v = json.loads(v)
                            except ValueError:
                                continue
                        wrong = type(v) is not type(orig)
                        wrong = wrong or (isinstance(orig, list) and len(v) != len(orig))
                        wrong = wrong or (isinstance(orig, dict) and set(v) != set(orig))
                        if wrong:
                            continue                                              # wrong shape -> keep English
                        tr[k] = {"v": v}
                    write_json(store.system(f"ui_{lang}.json"), tr)
                finally:
                    UI_JOBS.discard(lang)
            threading.Thread(target=job, daemon=True).start()
            self._json({"ok": True})

        def _refresh(self):
            """'↻ Aktualisieren' button: one full run in the background (same as the hourly run)."""
            from . import einrichtung
            if RUN_STATE["laeuft"] or einrichtung.lauf_aktiv(store):
                # another run (the first run of the installer, the hourly run, the other device) holds the lock: a new
                # run would be skipped without a word – the button looked dead. Say so instead.
                return self._json({"ok": True, "schon": True})
            try:                # while the first reading is not finished, the button gives the AI more time than a refresh
                minuten = 10 if einrichtung.stand(store, laeuft=False)["fertig"] else 30
            except Exception:
                minuten = 10

            def job():
                RUN_STATE["laeuft"] = True
                try:
                    from . import config as cfgmod
                    from .__main__ import full_run
                    cfg = cfgmod.load()
                    full_run(cfg, store, ki_minutes=minuten, log=lambda *a: None, force=True)
                finally:
                    RUN_STATE["laeuft"] = False
            threading.Thread(target=job, daemon=True).start()
            self._json({"ok": True})

        def _status(self):
            """✓ erledigt / ✕ verworfen / null = zurück. Readable for the user and for the AI (briefings skip these)."""
            try:
                n = int(self.headers.get("Content-Length") or 0)
                d = json.loads(self.rfile.read(n) or b"{}")
                key, status = d.get("key"), d.get("status")
                if not isinstance(key, str) or status not in ("erledigt", "verworfen", None):
                    raise ValueError("key/status ungültig")
                with lock:
                    path = store.student("erledigt.json")
                    data = read_json(path, {}) or {}
                    # A window that was opened before a mark was set elsewhere (other device, Claude) still shows the
                    # item as open. Its click must not replace the newer mark and its note (23.11.: "sent by mail"
                    # became a bare "verworfen"). The page says what it believed ("war"); if that is outdated,
                    # nothing is written and the page gets the current entry.
                    cur = data.get(key) if isinstance(data.get(key), dict) else None
                    if "war" in d and (cur or {}).get("status") != d["war"]:
                        return self._json({"ok": False, "konflikt": True, "aktuell": cur})
                    if status:
                        data[key] = {"status": status, "zeit": datetime.now().isoformat(timespec="seconds"),
                                     "text": str(d.get("text") or "")[:300]}
                    else:
                        data.pop(key, None)
                    write_json(path, data)
                self._json({"ok": True})
            except Exception as e:
                self._json({"fehler": str(e)}, 400)

    return H


AUTO_ALT_MIN = 75       # a run is due when the last one is older than this (a working hourly job keeps it below)
AUTO_PAUSE_S = 600      # look every 10 minutes
AUTO_VERSUCH_MIN = 60   # after an own try (also a failed one, e.g. offline) wait this long


def auto_faellig(store: Store, cfg, now: datetime | None = None, letzter_versuch: datetime | None = None) -> bool:
    """Should the open app start a run itself? Where the hourly background job works, the last run is never old enough,
    so this does nothing. Where no job can run (Mac with the data folder in iCloud Drive) or the laptop was asleep, the
    open app keeps the data fresh. Never on a view-only device, never at night, never while a run is working.
    Switch off: "auto_lauf": false under "extra" in config.json."""
    from . import einrichtung
    now = now or datetime.now()
    extra = (cfg.extra or {}) if cfg else {}
    if not cfg or extra.get("rolle", "haupt") == "zweit" or extra.get("auto_lauf") is False:
        return False
    if not 7 <= now.hour < 23 or RUN_STATE["laeuft"] or einrichtung.lauf_aktiv(store):
        return False
    if letzter_versuch and (now - letzter_versuch).total_seconds() < AUTO_VERSUCH_MIN * 60:
        return False
    last = read_json(store.system("letzter_lauf.json"), {}) or {}
    try:
        alt = (now - datetime.fromisoformat(last["ende"])).total_seconds() / 60
    except (KeyError, ValueError, TypeError):
        return True                                  # no run yet
    return alt >= AUTO_ALT_MIN


def auto_lauf(store: Store, log=lambda m: None, start_nach: float = 120) -> None:
    import time as _t
    from . import config as cfgmod
    versuch = None
    _t.sleep(start_nach)                             # let the app start (and a first run of the installer take the lock)
    while True:
        try:
            cfg = cfgmod.load()
            if auto_faellig(store, cfg, letzter_versuch=versuch):
                versuch = datetime.now()
                RUN_STATE["laeuft"] = True
                try:
                    from .__main__ import full_run
                    rep = full_run(cfg, store, ki_minutes=25, log=lambda *a: None)
                    log("Lauf durch die offene App: " + ("ok" if rep.get("ok") else str(rep.get("uebersprungen") or rep.get("fehler"))[:120]))
                finally:
                    RUN_STATE["laeuft"] = False
        except Exception as e:                       # the app must keep running whatever a run does
            log("Lauf durch die offene App fehlgeschlagen: " + repr(e)[:200])
        _t.sleep(AUTO_PAUSE_S)


def open_window(url: str) -> None:
    """Open SyllaAI as its own app window (no tabs/address bar) via Chrome/Edge app mode; fallback: default browser."""
    import os, shutil, subprocess, sys
    cands = []
    if sys.platform == "darwin":
        for app in ("Google Chrome", "Microsoft Edge", "Brave Browser"):
            if os.path.isdir(f"/Applications/{app}.app"):
                subprocess.Popen(["open", "-na", app, "--args", f"--app={url}", "--window-size=1440,900"])
                return
    elif os.name == "nt":
        pf = [os.environ.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        cands = [os.path.join(p, *rel) for p in pf if p for rel in (("Google", "Chrome", "Application", "chrome.exe"),
                                                                     ("Microsoft", "Edge", "Application", "msedge.exe"))]
    else:
        cands = [shutil.which(x) or "" for x in ("google-chrome", "chromium", "microsoft-edge")]
    for c in cands:
        if c and os.path.isfile(c):
            subprocess.Popen([c, f"--app={url}", "--window-size=1440,900"])
            return
    webbrowser.open(url)


def code_fingerprint() -> str:
    """Changes whenever the program files change (update) -> the service restarts itself, open pages reload."""
    import hashlib
    from pathlib import Path
    base = Path(__file__).parent
    h = hashlib.sha1()
    for f in sorted(list(base.glob("*.py")) + list((base / "assets").glob("*"))):
        try:
            h.update(f"{f.name}:{f.stat().st_mtime_ns}:{f.stat().st_size}".encode())
        except OSError:
            pass
    return h.hexdigest()[:12]


CODE = code_fingerprint()


def _port_file():
    from . import config as cfgmod
    return cfgmod.CONFIG_DIR / "port"


def _running(port: int) -> dict | None:
    """The /api/stand answer of a SyllaAI already listening on this port, else None."""
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/stand", timeout=1.5) as r:
            d = json.loads(r.read() or b"{}") if r.status == 200 else {}
            return d if isinstance(d, dict) and "code" in d else None
    except Exception:
        return None


def raise_window(port: int) -> bool:
    """Bring the already open SyllaAI window to the front instead of opening another one (Mac test 22.11.:
    every double click left one more window). False = could not -> caller opens a new window."""
    import subprocess, sys
    try:
        if sys.platform == "darwin":
            import os
            for app in ("Google Chrome", "Microsoft Edge", "Brave Browser"):
                if not os.path.isdir(f"/Applications/{app}.app"):     # unknown app name -> macOS asks "Where is …?"
                    continue
                script = "\n".join([
                    f'if application "{app}" is running then',
                    f' tell application "{app}"',
                    '  repeat with w in windows',
                    '   repeat with t in tabs of w',
                    f'    if URL of t starts with "http://127.0.0.1:{port}" then',
                    '     set index of w to 1',
                    '     activate',
                    '     return "ok"',
                    '    end if',
                    '   end repeat',
                    '  end repeat',
                    ' end tell',
                    'end if',
                    'return ""'])
                r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
                if r.stdout.strip() == "ok":
                    return True
            return False
        if sys.platform == "win32":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "(New-Object -ComObject WScript.Shell).AppActivate('Mr. Mackey')"],
                               capture_output=True, text=True, timeout=10, creationflags=0x08000000)
            return r.stdout.strip().lower() == "true"
    except Exception:
        pass
    return False


def run(store: Store, port: int = PORT, open_browser: bool = True, service: bool = False) -> None:
    import os, sys, time
    from .storage import heal_conflicts
    try:
        for h in heal_conflicts(store.root):
            print("Sync-Konflikt repariert:", h)
    except Exception:
        pass
    # already running (service at login, or double click twice)? -> only show the window
    pf = _port_file()
    known = int(pf.read_text().strip()) if pf.exists() and pf.read_text().strip().isdigit() else port
    for p in dict.fromkeys([known, port]):
        st = _running(p)
        if st is not None:
            seen = st.get("fenster_vor")
            if open_browser and not (seen is not None and seen < 75 and raise_window(p)):
                open_window(f"http://127.0.0.1:{p}/")
            print("Mr. Mackey läuft bereits – Fenster geöffnet.")
            return
    srv = None
    t_end = time.time() + 12               # after a self-restart the old process may still hold the port a moment
    while srv is None and time.time() < t_end:
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(store))
        except OSError:
            time.sleep(0.5)
    if srv is None:                          # port really used by another program -> next free one, remembered
        for p in range(port + 1, port + 10):
            try:
                srv = ThreadingHTTPServer(("127.0.0.1", p), make_handler(store))
                break
            except OSError:
                continue
    if not srv:
        raise SystemExit(f"Kein freier Port zwischen {port} und {port + 9}")
    real = srv.server_address[1]
    try:
        pf.parent.mkdir(parents=True, exist_ok=True)
        pf.write_text(str(real))
    except OSError:
        pass
    url = f"http://127.0.0.1:{real}/"
    print(f"✓ Mr. Mackey läuft: {url}  (beenden: Strg+C)")
    if open_browser:
        open_window(url)

    restart = {"now": False}

    def applog(msg):
        try:
            from .config import CONFIG_DIR
            with open(CONFIG_DIR / "lauf.log", "a", encoding="utf-8") as f:
                f.write(f"[app {time.strftime('%Y-%m-%d %H:%M')}] {msg}\n")
        except OSError:
            pass
    try:
        from . import symbole
        symbole.sync(log=applog)             # after a self-update no installer runs: refresh the app icon here
    except Exception as e:
        applog("App-Symbol: " + repr(e)[:200])
    try:
        from . import selbst_update, config as cfgmod
        selbst_update.start(store, cfgmod.load(), RUN_STATE, log=applog)
    except Exception as e:
        applog("Start Zusatzdienste: " + repr(e)[:200])

    def watch():                             # program updated -> restart with the new code (not during a run)
        n = 0
        while True:
            time.sleep(20)
            n += 1
            if n % 15 == 0 and not RUN_STATE["laeuft"]:     # every 5 min: cloud conflict copies made while the app is open
                try:
                    for h in heal_conflicts(store.root):
                        applog("Sync-Konflikt repariert: " + h)
                except Exception:
                    pass
            if code_fingerprint() != CODE and not RUN_STATE["laeuft"] and not UI_JOBS and not CHECK_JOBS:
                restart["now"] = True
                srv.shutdown()                   # serve_forever() returns in the main thread -> decision below
                return
    threading.Thread(target=watch, daemon=True).start()
    threading.Thread(target=auto_lauf, args=(store, applog), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("beendet")
        return
    srv.server_close()
    if not restart["now"]:
        return
    if service:                              # supervised ('syllaai dienst' / launchd) -> exit code 3 = restart now
        sys.stdout.flush()
        os._exit(3)
    args = [sys.executable, "-m", "syllaai", "app", "--no-browser", "--port", str(port)]
    if os.name == "nt":                      # unsupervised (started by double click): start the new version ourselves
        import subprocess
        subprocess.Popen(args, cwd=os.getcwd(), creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                         | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0))
        os._exit(0)
    os.execv(sys.executable, args)
