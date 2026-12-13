"""SyllaAI command line.

    python -m syllaai setup            # one-time setup (also: second device joins an existing folder)
    python -m syllaai status           # device config, data folder, AI status
    python -m syllaai run              # full run: Canvas -> contents -> filter -> AI -> analysis -> dashboard
    python -m syllaai app              # local program: dashboard + learning, saves progress
    python -m syllaai ki [--plan]      # AI pipeline only (--plan: show what would be done)
    python -m syllaai eval             # check the current data against the confirmed test cases
    python -m syllaai update           # check for a new version now and install it

Several devices can share one cloud data folder: only the device with role "haupt" fetches Canvas and
runs the AI; a lock file (_system/lock.json) prevents two runs at the same time.
Test/other folder: environment variable SYLLAAI_DATA overrides the data folder.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import traceback
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from . import config as cfgmod

LOCK_TTL_MIN = 90      # a crashed run (power off) blocks at most this long


def _cfg():
    cfg = cfgmod.load()
    if not cfg:
        raise SystemExit("Mr. Mackey ist noch nicht eingerichtet: python -m syllaai setup")
    if os.environ.get("SYLLAAI_DATA"):
        cfg.data_dir = os.environ["SYLLAAI_DATA"]
    return cfg


def _store(cfg):
    from .storage import Store
    return Store(cfg.data_path)


def device_name() -> str:
    """Human-readable label only – hostnames change with the network (…fritz.box ↔ ….local)."""
    return socket.gethostname()


def device_id() -> str:
    """Stable ID of this computer: created once, kept in the LOCAL config dir (never synced).
    Locks, the 45-min rule and roles compare this ID, not the hostname (issue #3)."""
    p = cfgmod.CONFIG_DIR / "device_id"
    try:
        v = p.read_text(encoding="utf-8").strip()
        if v:
            return v
    except OSError:
        pass
    v = uuid.uuid4().hex[:12]
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v, encoding="utf-8")
    except OSError:
        return "host-" + device_name()          # cannot persist: fall back to the hostname
    return v


def is_this_device(entry: dict | None) -> bool:
    """Was this lock/run entry written by this computer? Entries of older versions have no ID → hostname."""
    if not entry:
        return False
    if entry.get("geraet_id"):
        return entry["geraet_id"] == device_id()
    return entry.get("geraet") == device_name()


def pid_alive(pid) -> bool:
    """Is this process (on THIS computer) still running? Never use os.kill(pid, 0) on Windows – it terminates."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def acquire_lock(store, what: str) -> bool:
    from .storage import read_json, write_json
    p = store.system("lock.json")
    cur = read_json(p, None)
    if cur:
        try:
            age = datetime.now() - datetime.fromisoformat(cur["seit"])
        except (KeyError, ValueError):
            age = timedelta(days=1)
        here = is_this_device(cur)
        same_proc = here and cur.get("pid") == os.getpid()
        dead = here and not same_proc and not pid_alive(cur.get("pid"))   # crashed/killed run on this computer
        if age < timedelta(minutes=LOCK_TTL_MIN) and not same_proc and not dead:
            # any OTHER process – also on this device (hourly run vs. refresh button) – holds the lock
            print(f"Läuft gerade auf „{cur.get('geraet')}“ ({cur.get('was')}, seit {cur.get('seit')}) – übersprungen.")
            return False
    write_json(p, {"geraet": device_name(), "geraet_id": device_id(), "pid": os.getpid(), "was": what,
                   "seit": datetime.now().isoformat(timespec="seconds")})
    return True


def release_lock(store) -> None:
    from .storage import read_json
    p = store.system("lock.json")
    cur = read_json(p, None)
    if cur and is_this_device(cur) and cur.get("pid") == os.getpid():
        p.unlink(missing_ok=True)


def is_offline_error(e: BaseException) -> bool:
    """True if the run failed only because the network/Canvas was unreachable (issue #2)."""
    names = ("ConnectionError", "ConnectTimeout", "ReadTimeout", "Timeout", "NameResolutionError", "MaxRetryError",
             "gaierror", "ConnectionRefusedError", "ConnectionResetError")
    seen = 0
    while e is not None and seen < 10:
        if type(e).__name__ in names or isinstance(e, (socket.gaierror, ConnectionError, TimeoutError)):
            return True
        e = e.__cause__ or e.__context__
        seen += 1
    return False


def full_run(cfg, store, ki_minutes: float = 25, log=print, force: bool = False) -> dict:
    from .canvas import Canvas
    from .storage import write_json
    from . import crawl, content, filter as flt, analyze, dashboard, ki, lernen
    rep = {"start": datetime.now().isoformat(timespec="seconds"), "geraet": device_name(), "geraet_id": device_id(),
           "schritte": {}}
    # keep logs small (hourly runs append forever otherwise)
    for lg in (cfgmod.CONFIG_DIR / "lauf.log", store.system("ki_log.jsonl")):
        try:
            if lg.exists() and lg.stat().st_size > 2_000_000:
                lg.replace(lg.with_name(lg.name + ".1"))
        except OSError:
            pass
    rolle = (cfg.extra or {}).get("rolle", "haupt")
    from .storage import heal_conflicts, sturm, STURM_RUHE_H
    from . import schreiber
    # only ONE device writes the program's files (badge _system/schreiber.json) – "auto" and "haupt" included
    sch = schreiber.pruefen(store, rolle, uebernehmen=False)
    if not sch["darf"]:
        rep["uebersprungen"] = "liest nur" + (f" – {sch['inhaber'].get('geraet')} schreibt" if sch.get("inhaber") else "")
        if sch.get("warnung"):
            rep["warnung"] = sch["warnung"]
            log("  " + sch["warnung"])
        if sch["grund"] in ("wartet_auf_uebergabe", "uebergeben"):
            # "haupt" leaves its hand-over wish · the "auto" holder hands the badge over (then never writes again)
            schreiber.pruefen(store, rolle)
            if sch["grund"] == "uebergeben":
                rep["uebersprungen"] = f"Schreiber-Ausweis an {sch.get('wunsch_geraet') or 'das Hauptgerät'} übergeben"
        rep["ende"] = datetime.now().isoformat(timespec="seconds")
        return rep
    st = sturm(store.root)
    if st:                                           # sync client stuck: writing would only make more copies
        rep["uebersprungen"] = (f"Sync-Stau: {st['offen']} offene Konfliktkopien – Lauf pausiert, "
                                f"bis {STURM_RUHE_H} Stunden lang keine neue entsteht")
        log("  " + rep["uebersprungen"])
        rep["ende"] = datetime.now().isoformat(timespec="seconds")
        return rep
    try:
        healed = heal_conflicts(store.root)          # cloud sync conflict copies ("state 2.json") -> repaired first
        if healed:
            rep["schritte"]["konflikte"] = healed
            log("  Sync-Konflikte repariert: " + "; ".join(healed[:5]))
    except Exception as e:
        rep["schritte"]["konflikte"] = [repr(e)[:200]]
    try:
        if rolle in ("haupt", "auto"):
            # several devices may run (whichever is on): skip if another device finished a good run recently
            from .storage import read_json
            last = read_json(store.system("letzter_lauf.json"), {}) or {}
            try:
                fresh = last.get("ok") and not is_this_device(last) and \
                    datetime.now() - datetime.fromisoformat(last["ende"]) < timedelta(minutes=45)
            except (KeyError, ValueError):
                fresh = False
            if fresh and not force:
                rep["uebersprungen"] = f"{last.get('geraet')} lief um {last.get('ende', '')[11:16]}"
                return rep
            if not acquire_lock(store, "run"):
                rep["uebersprungen"] = "lock"
                return rep
            if not schreiber.pruefen(store, rolle)["darf"]:   # take/refresh the badge right before writing
                rep["uebersprungen"] = "liest nur"
                return rep
            from . import token_renew
            try:
                rep["schritte"]["token"] = token_renew.renew_if_needed(cfg, log=log)
            except Exception as e:                  # renewal problem must not stop the run while the token still works
                rep["schritte"]["token"] = {"erneuert": False, "fehler": repr(e)[:200]}
            cv = Canvas(cfg.canvas_url, cfg.token(), pause=0.05)
            c = crawl.run(cv, store, log=lambda *_: None)
            rep["schritte"]["canvas"] = {"kurse": len(c["courses"]), "anfragen": c["requests"]}
            from . import nachrichten, feedback
            for name, fn in (("inbox", nachrichten.crawl_inbox), ("feedback", feedback.crawl)):
                try:
                    rep["schritte"][name] = fn(cv, store, log=log)
                except Exception as e:                  # optional sources never stop the run
                    rep["schritte"][name] = {"fehler": repr(e)[:200]}
            for cid, co in (store.state().get("courses") or {}).items():
                content.convert_course(cv, store, int(cid), store.resolve(co["dir"]), cfg.canvas_url, log=lambda *_: None)
            flt.run(store, log=lambda *_: None)
            analyze.run(store, log=lambda *_: None)        # first pass: AI tasks see current data
            from . import ordner
            try:
                ordner.run(store, cfg, log=log)            # own files first: the AI may judge project steps from them
            except Exception as e:
                rep["schritte"]["ordner"] = repr(e)[:200]
            k = ki.Pipeline(store, log=log, canvas=cv, eigene_root=ordner.root(cfg)).run(max_minutes=ki_minutes)
            rep["schritte"]["ki"] = {x: k[x] for x in ("geplant", "ok", "fehler", "abgebrochen")}
            analyze.run(store, log=lambda *_: None)        # second pass with fresh AI results
            from . import kalender_sync
            try:
                rep["schritte"]["kalender"] = kalender_sync.run(store, cv, log=log)
            except Exception as e:
                rep["schritte"]["kalender"] = {"fehler": repr(e)[:200]}
            lernen.write_profile(store)
            from . import inhalt
            try:
                rep["schritte"]["uebersetzung"] = inhalt.run(store, log=log)   # content into the extra UI languages
            except Exception as e:
                rep["schritte"]["uebersetzung"] = {"fehler": repr(e)[:200]}
            rep["schritte"]["dashboard"] = str(dashboard.build(store))
            from . import kontext
            kontext.write(store)
            from . import briefing
            try:
                b = briefing.run_if_due(store, log=log)
                if b is not None:
                    rep["schritte"]["briefing"] = b
                rep["schritte"]["meldungen"] = briefing.run_notifications(store, log=log)
            except Exception as e:            # a failed delivery must not fail the whole run
                rep["schritte"]["briefing"] = {"ok": False, "hinweis": repr(e)[:300]}
        # second device: writes nothing here – the local program builds the page live
        rep["ok"] = True
    except Exception as e:
        rep["ok"] = False
        rep["fehler"] = f"{type(e).__name__}: {e}"
        rep["trace"] = traceback.format_exc()[-2000:]
        rep["offline"] = is_offline_error(e)
        log(f"✗ Lauf abgebrochen{' (offline)' if rep['offline'] else ''}: {rep['fehler']}")
    finally:
        rep["ende"] = datetime.now().isoformat(timespec="seconds")
        if rep.get("offline"):                     # no network: keep the last good run, just note the attempt
            write_json(store.system("offline_versuch.json"), rep)
        elif not rep.get("uebersprungen"):         # a skipped run must not hide the other device's run
            write_json(store.system("letzter_lauf.json"), rep)
        release_lock(store)
    return rep


def supervise() -> int:
    """Tiny supervisor (started at login): keeps 'syllaai app' alive. Exit code 3 = program updated -> restart now;
    anything else (crash) -> restart after 10 s. The supervisor itself never needs an update."""
    import subprocess
    import time
    from . import config as cfgmod
    log = cfgmod.CONFIG_DIR / "dienst.log"
    cfgmod.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    fails = 0
    while True:
        t0 = time.time()
        try:
            if log.exists() and log.stat().st_size > 1_000_000:
                log.replace(log.with_suffix(".log.1"))
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} start\n")
                f.flush()
                rc = subprocess.call([sys.executable, "-m", "syllaai", "app", "--no-browser", "--dienst"],
                                     cwd=str(Path(__file__).resolve().parent.parent), stdout=f, stderr=f, creationflags=flags,
                                     env={**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"})
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} ende rc={rc}\n")
        except Exception as e:
            rc = -1
            try:
                with open(log, "a", encoding="utf-8") as f:
                    f.write(f"supervisor: {e!r}\n")
            except OSError:
                pass
        if rc == 3:                     # update -> restart immediately
            fails = 0
            continue
        fails = fails + 1 if time.time() - t0 < 60 else 1
        time.sleep(min(10 * fails, 300))   # crash loop protection


def main(argv=None) -> int:
    if sys.stdout is None or sys.stderr is None:
        # started without a console (Windows pythonw: scheduled run, service) -> write into the log file
        try:
            cfgmod.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            f = open(cfgmod.CONFIG_DIR / "lauf.log", "a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stdout or f
            sys.stderr = sys.stderr or f
        except OSError:
            import io
            sys.stdout = sys.stdout or io.StringIO()
            sys.stderr = sys.stderr or io.StringIO()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="syllaai")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup")
    s.add_argument("--answers", help="JSON file with answers (non-interactive)")
    sub.add_parser("status")
    s = sub.add_parser("eval", help="check Mr. Mackey against the confirmed test cases (hit rate + errors)")
    s.add_argument("--datei", help="other case file (default: _system/eval_faelle.json in the data folder)")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    sub.add_parser("update", help="check for a new version now and install it")
    sub.add_parser("crawl")
    sub.add_parser("content")
    sub.add_parser("filter")
    sub.add_parser("analyze")
    sub.add_parser("dashboard")
    s = sub.add_parser("run")
    s.add_argument("--ki-minuten", type=float, default=25)
    s = sub.add_parser("app")
    s.add_argument("--no-browser", action="store_true")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--dienst", action="store_true", help="als Hintergrund-Dienst (Neustart durch das System)")
    u = sub.add_parser("uninstall", help="remove Mr. Mackey from this computer (data folder is kept)")
    u.add_argument("--yes", action="store_true")
    sub.add_parser("dienst", help="Hintergrund-Dienst: hält das Dashboard am Laufen, startet nach Updates/Abstürzen neu")
    s = sub.add_parser("doctor", help="check that everything Mr. Mackey needs is there – with what to do for each point")
    s.add_argument("--claude", action="store_true", help="only: Claude Code found and logged in (used by the installer)")
    s.add_argument("--schnell", action="store_true", help="without the small test call to Claude and without asking Canvas")
    s = sub.add_parser("ki")
    s.add_argument("--plan", action="store_true", help="nur anzeigen, was zu tun wäre")
    s.add_argument("--nur", help="nur Aufgaben, deren Schlüssel so beginnt (z. B. kursregeln)")
    s.add_argument("--limit", type=int)
    s.add_argument("--minuten", type=float, default=25)
    s.add_argument("--parallel", type=int, default=2)
    s.add_argument("--erneut", help="diese Aufgaben neu lesen, auch wenn unverändert (z. B. kursregeln:1359 oder kapitel)")
    a = ap.parse_args(argv)

    if a.cmd == "setup":
        from . import setup_wizard
        answers = json.load(open(a.answers, encoding="utf-8")) if a.answers else None
        setup_wizard.run(answers, interactive=answers is None)
        return 0

    if a.cmd == "doctor" and a.claude:                  # also before the setup: needs no settings
        from . import doctor
        c0 = cfgmod.load()
        de = bool(c0 and c0.language == "de")
        return doctor.drucken(doctor.claude(de, call=not a.schnell), de)

    cfg = _cfg()
    store = _store(cfg)

    if a.cmd == "doctor":
        from . import doctor
        de = cfg.language == "de"
        return doctor.drucken(doctor.pruefen(cfg, store, call=not a.schnell, canvas=not a.schnell), de)
    if a.cmd == "dienst":
        return supervise()
    if a.cmd == "update":
        from . import selbst_update
        if selbst_update.run_in_progress(store):
            print("Gerade läuft ein Lauf auf diesem Gerät – bitte danach noch einmal: syllaai update")
            return 1
        before = selbst_update.installed_version()
        if selbst_update.check_and_install(cfg, log=print, force=True):
            print(f"✓ Update installiert: {before} → {selbst_update.installed_version()}. Die App startet in etwa 20 Sekunden von selbst neu.")
        else:
            print(f"Mr. Mackey ist aktuell (Version {before}).")
        return 0
    if a.cmd == "uninstall":
        from . import deinstall
        return deinstall.run(yes=a.yes)
    if a.cmd == "app":
        from . import app
        app.run(store, port=a.port, open_browser=not a.no_browser, service=a.dienst)
        return 0
    if a.cmd == "run":
        rep = full_run(cfg, store, a.ki_minuten)
        if rep.get("uebersprungen"):
            return 0
        k = rep["schritte"].get("ki") or {}
        print(f"{'✓' if rep.get('ok') else '✗'} Lauf · Canvas {rep['schritte'].get('canvas', '–')} · KI {k or '–'}")
        return 0 if rep.get("ok") else 1
    if a.cmd == "ki":
        from . import ki
        from .canvas import Canvas
        cv = Canvas(cfg.canvas_url, cfg.token())
        from . import ordner
        p = ki.Pipeline(store, canvas=cv, erneut=a.erneut, eigene_root=ordner.root(cfg))
        if a.plan:
            todo = [(t, r) for t, r in p.plan() if not a.nur or t.key.startswith(a.nur)]
            for t, r in todo:
                print(f"  [{t.prio}] {t.titel} – {r}")
            print(f"{len(todo)} Aufgaben · Claude Code: {ki.find_claude() or 'NICHT GEFUNDEN'}")
            return 0
        if not acquire_lock(store, "ki"):
            return 0
        try:
            rep = p.run(max_minutes=a.minuten, workers=a.parallel, only=a.nur, limit=a.limit)
        finally:
            release_lock(store)
        print(f"KI: {rep['ok']} ok · {rep['fehler']} Fehler · geplant {rep['geplant']}" + (f" · abgebrochen: {rep['abgebrochen']}" if rep["abgebrochen"] else ""))
        return 0 if not rep["fehler"] else 1
    if a.cmd == "crawl":
        from .canvas import Canvas
        from . import crawl
        rep = crawl.run(Canvas(cfg.canvas_url, cfg.token()), store)
        print(f"✓ {len(rep['courses'])} Kurse · {rep['requests']} Anfragen · neu: {rep['new_courses']} · eingeladen: {rep['invited']} · Syllabus geändert: {rep['changed_syllabus']}")
        return 0
    if a.cmd == "dashboard":
        from . import dashboard
        print(f"✓ {dashboard.build(store)}")
        return 0
    if a.cmd == "eval":
        from . import eval as evalmod
        try:
            rep = evalmod.run(store.root, a.datei)
        except FileNotFoundError as e:
            print(e)
            return 1
        print(json.dumps(rep, ensure_ascii=False, indent=1) if a.json else evalmod.bericht(rep))
        return 0 if rep["richtig"] == rep["gesamt"] else 1
    if a.cmd == "analyze":
        from . import analyze
        analyze.run(store)
        return 0
    if a.cmd == "filter":
        from . import filter as flt
        flt.run(store)
        return 0
    if a.cmd == "content":
        from .canvas import Canvas
        from . import content
        cv = Canvas(cfg.canvas_url, cfg.token(), pause=0.1)
        for cid, c in (store.state().get("courses") or {}).items():
            content.convert_course(cv, store, int(cid), store.resolve(c["dir"]), cfg.canvas_url)
        print(f"✓ Inhalte · {cv.requests_made} Anfragen")
        return 0
    if a.cmd == "status":
        from . import ki
        print(json.dumps({"canvas_url": cfg.canvas_url, "data_dir": cfg.data_dir, "language": cfg.language,
                          "rolle": (cfg.extra or {}).get("rolle", "haupt"), "version": __import__("syllaai").__version__, "geraet": device_name(), "geraet_id": device_id(),
                          "claude_code": ki.find_claude(), "ki": ki.status(store)}, indent=2, ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
