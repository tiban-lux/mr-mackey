"""`syllaai doctor` – is everything there that Mr. Mackey needs? Plain sentences, each with what to do.

The installer calls `syllaai doctor --claude` and offers to check again: before, it only printed a warning when Claude
Code was missing, never checked the login, and went on – the user ended up with a dashboard that understood nothing.
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from .storage import Store, read_json


def _p(ok, was: str, tun: str = "") -> dict:
    return {"ok": ok, "was": was, "tun": tun}          # ok: True | False | None (= a note, not a problem)


def claude(de: bool, call: bool = True) -> list[dict]:
    """Claude Code found + logged in (one tiny call)."""
    from . import ki
    exe = ki.find_claude()
    if not exe:
        return [_p(False, "Claude Code wurde nicht gefunden." if de else "Claude Code was not found.",
                   ("Installieren: " if de else "Install: ") +
                   ("irm https://claude.ai/install.ps1 | iex   (PowerShell)" if sys.platform == "win32" else "curl -fsSL https://claude.ai/install.sh | bash") +
                   (" – danach „claude“ starten und /login eingeben." if de else " – then start “claude” and type /login."))]
    out = [_p(True, f"Claude Code: {exe}")]
    if not call:
        return out
    try:
        ki.call_claude("Antworte mit ok=true.", {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
                       Path.home(), tools="", timeout=120)
        out.append(_p(True, "Claude Code ist angemeldet." if de else "Claude Code is logged in."))
    except ki.KIError as e:
        if e.kind == "nicht_angemeldet":
            out.append(_p(False, "Claude Code ist nicht angemeldet." if de else "Claude Code is not logged in.",
                          "Im Terminal „claude“ starten, /login eingeben, anmelden, mit /exit beenden." if de else
                          "Start “claude” in the Terminal, type /login, sign in, leave with /exit."))
        elif e.kind == "limit":
            out.append(_p(None, "Claude Code ist angemeldet, das Nutzungslimit ist gerade erreicht." if de else
                          "Claude Code is logged in, the usage limit is reached right now.",
                          "Nichts zu tun – Mr. Mackey liest weiter, sobald das Limit wieder frei ist." if de else
                          "Nothing to do – Mr. Mackey continues when the limit is free again."))
        else:
            out.append(_p(False, ("Claude Code antwortet nicht: " if de else "Claude Code does not answer: ") + e.msg[:160],
                          "Im Terminal „claude“ starten und prüfen, ob es dort läuft." if de else
                          "Start “claude” in the Terminal and see whether it works there."))
    return out


def pruefen(cfg, store: Store | None, call: bool = True, canvas: bool = True) -> list[dict]:
    de = (getattr(cfg, "language", None) or "en") == "de"
    out: list[dict] = []
    rolle = (cfg.extra or {}).get("rolle", "haupt")
    zweit = rolle == "zweit"
    # data folder
    root = Path(cfg.data_dir)
    try:
        probe = root / "_system" / ".doctor"
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        out.append(_p(True, ("Datenordner beschreibbar: " if de else "Data folder writable: ") + str(root)))
    except OSError as e:
        out.append(_p(False, ("Datenordner nicht beschreibbar: " if de else "Data folder not writable: ") + f"{root} ({e.__class__.__name__})",
                      "Ordner prüfen oder „syllaai setup“ erneut ausführen." if de else "Check the folder or run “syllaai setup” again."))
    if zweit:
        out.append(_p(None, "Zweitgerät: zeigt nur an. Canvas und Claude laufen auf dem Hauptgerät – dort „syllaai doctor“ ausführen." if de else
                      "Second device: view only. Canvas and Claude run on the main device – run “syllaai doctor” there."))
    else:
        if canvas:
            try:
                from .canvas import Canvas
                me = Canvas(cfg.canvas_url, cfg.token()).get("users/self/profile")
                out.append(_p(True, ("Canvas-Zugang gültig" if de else "Canvas access valid") + (f" ({me.get('short_name') or me.get('name')})" if isinstance(me, dict) and (me.get("short_name") or me.get("name")) else "")))
            except Exception as e:
                out.append(_p(False, ("Canvas-Zugang geht nicht: " if de else "Canvas access fails: ") + str(e)[:120],
                              "„syllaai setup“ ausführen und ein neues Token eintragen." if de else "Run “syllaai setup” and enter a new token."))
        out += claude(de, call)
        if sys.platform == "darwin" and "Mobile Documents" in str(root):
            out.append(_p(None, "Der Datenordner liegt in iCloud Drive: Auf diesem Mac läuft nichts von selbst im Hintergrund." if de else
                          "The data folder is in iCloud Drive: on this Mac nothing runs by itself in the background.",
                          "Mr. Mackey aktualisiert nur, wenn du in der App auf „Aktualisieren“ klickst (oder „syllaai run“), oder wenn ein anderes Gerät die Läufe macht." if de else
                          "Mr. Mackey only updates when you click “Refresh” in the app (or “syllaai run”), or when another device does the runs."))
    if store is None:
        return out
    # last run
    last = read_json(store.system("letzter_lauf.json"), {}) or {}
    if not last:
        out.append(_p(None, "Noch kein Lauf gemacht." if de else "No run yet.",
                      "„syllaai run“ starten oder in der App auf „Aktualisieren“ klicken." if de else "Start “syllaai run” or click “Refresh” in the app."))
    elif last.get("ok"):
        out.append(_p(True, ("Letzter Lauf: " if de else "Last run: ") + f"{str(last.get('ende', ''))[:16].replace('T', ' ')} ({last.get('geraet')})"))
        try:
            alt = (datetime.now() - datetime.fromisoformat(last["ende"])).total_seconds() / 3600
            if alt > 26:
                out.append(_p(None, (f"Der letzte Lauf ist {int(alt)} Stunden her." if de else f"The last run was {int(alt)} hours ago."),
                              "Läuft der Hintergrund-Lauf? Sonst in der App auf „Aktualisieren“ klicken." if de else "Is the background run working? Otherwise click “Refresh” in the app."))
        except (KeyError, ValueError):
            pass
    else:
        out.append(_p(False, ("Letzter Lauf fehlgeschlagen: " if de else "Last run failed: ") + str(last.get("fehler"))[:160],
                      "„syllaai run“ im Terminal starten und die Meldung lesen." if de else "Start “syllaai run” in the Terminal and read the message."))
    # what is read
    if store.system("state.json").exists():
        from . import einrichtung
        e = einrichtung.stand(store)
        i = 0 if de else 1
        if e["fertig"]:
            out.append(_p(True, "Alles gelesen (Kalender, Kursregeln, Projekte, Lernmaterial, Anwesenheit)." if de else
                          "Everything read (calendar, course rules, projects, study material, attendance)."))
        else:
            offen = [einrichtung.NAME[k][i] for k, b in e["bausteine"].items() if b["zustand"] in ("laeuft", "wartet", "fehler")]
            out.append(_p(False if e["grund"] in einrichtung.STOPP else None,
                          ("Noch nicht gelesen: " if de else "Not read yet: ") + ", ".join(offen) + ".", e["tun"] if de else e["tun_en"]))
        lage = read_json(store.system("lage.json"), {}) or {}
        done = read_json(store.student("erledigt.json"), {}) or {}
        for c in einrichtung.selbstcheck(store, lage, e) if lage else []:
            if not done.get(c["key"]):
                out.append(_p(None, c["text"] if de else c["text_en"]))
    return out


def drucken(punkte: list[dict], de: bool = True, out=print) -> int:
    for p in punkte:
        out(f"{'✓' if p['ok'] else '✗' if p['ok'] is False else '!'} {p['was']}")
        if p.get("tun") and p["ok"] is not True:
            out(("    Das ist zu tun: " if de else "    What to do: ") + p["tun"])
    bad = sum(1 for p in punkte if p["ok"] is False)
    out("")
    out(("Alles in Ordnung." if de else "All good.") if not bad else
        (f"{bad} Punkt(e) brauchen dich – siehe ✗ oben." if de else f"{bad} point(s) need you – see ✗ above."))
    return 1 if bad else 0
