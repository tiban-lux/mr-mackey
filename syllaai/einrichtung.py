"""Setup state and self-check – what a new user (and every user after a run) can see about gaps.

Two questions, answered without any AI call:
- einrichtung: has Mr. Mackey read everything yet? Per block (calendar, course rules, projects, study material,
  attendance): fertig | laeuft | wartet | fehler – with the reason, so the page can say what to do.
  Before, a block that was not read yet was simply missing from the menu and nobody knew why.
- selbstcheck: gaps that will not close by themselves (no calendar file, a course without syllabus, slides without
  readable text, a group project that is only in the syllabus, a Canvas grade that is counted nowhere …).

Both go into lage.json (analyze) and are recalculated when the page is built (dashboard), so the page is right
while a run is still working.
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .storage import Store, read_json

STOPP = ("nicht_installiert", "nicht_angemeldet")       # the next run cannot do better – the user has to act
PAUSE = ("limit", "zeit", "tagesgrenze")                                # the next run continues by itself
BAUSTEINE = ("kalender", "kursregeln", "projekte", "lernen", "anwesenheit")
MIN_TEXT = 600                                           # same limit as ki._t_kapitel: less text = no cards


def lauf_aktiv(store: Store) -> bool:
    """Is a run working right now (this process or another one, this device or another)? Read from the lock."""
    from .__main__ import LOCK_TTL_MIN, is_this_device, pid_alive
    cur = read_json(store.system("lock.json"), None)
    if not isinstance(cur, dict):
        return False
    try:
        age = datetime.now() - datetime.fromisoformat(cur["seit"])
    except (KeyError, ValueError, TypeError):
        return False
    if age >= timedelta(minutes=LOCK_TTL_MIN):
        return False
    return not (is_this_device(cur) and not pid_alive(cur.get("pid")))


def _zustand(offen: int, laeuft: bool, abbruch: str | None, fehl_art: str | None) -> tuple[str, str | None]:
    if not offen:
        return "fertig", None
    if laeuft:
        return "laeuft", None
    if abbruch in STOPP:
        return "fehler", abbruch
    if abbruch in PAUSE:
        return "wartet", abbruch
    if fehl_art:
        return "fehler", fehl_art
    return "wartet", None


def _lern_ohne(base: Path) -> str | None:
    """Why a course has no study material although nothing is left to read: keine_dateien | keine_vorlesung | kein_text."""
    if (read_json(base / "lernen" / "lernstoff.json", {}) or {}).get("kapitel"):
        return None
    files = list((base / "dateien").glob("*.md"))
    if not files:
        return "keine_dateien"
    q = read_json(base / "lernen" / "quellen.json", None)
    if q is None:
        return None                                      # not sorted yet – that is "open", not "nothing there"
    vor = [x for x in q.get("quellen", []) if x.get("art") == "vorlesung"]
    return "kein_text" if vor else "keine_vorlesung"


def stand(store: Store, laeuft: bool | None = None) -> dict:
    """{"fertig", "laeuft", "grund", "bausteine": {name: {"zustand", "grund", "offen", "gesamt", …}}}"""
    from . import ki
    p = ki.Pipeline(store, log=lambda *a: None)
    alle = p.tasks()
    offen = {t.key for t, _ in p.offen(alle)}
    ks = p.kstate
    laeuft = lauf_aktiv(store) if laeuft is None else laeuft
    abbruch = (ks.get("_lauf") or {}).get("abbruch")
    kurse = [(cid, c, base) for cid, c, base in p.courses() if not c.get("info")]

    def fehl(keys) -> str | None:
        for k in keys:
            s = ks.get(k) or {}
            if s.get("ok") is False and s.get("art"):
                return s["art"]
        return None

    def block(keys_alle: list, extra: dict | None = None) -> dict:
        auf = [k for k in keys_alle if k in offen]
        z, g = _zustand(len(auf), laeuft, abbruch, fehl(auf))
        return {"zustand": z, "grund": g, "offen": len(auf), "gesamt": len(keys_alle), **(extra or {})}

    B: dict = {}
    # calendar ------------------------------------------------------------------------------------------------------
    hat_kal = any((read_json(f, {}) or {}).get("zeitraeume") for f in (store.root / "2_hochschule").glob("*/kalender.json"))
    kal_task = [t.key for t in alle if t.key == "kalender"]
    B["kalender"] = block(kal_task)
    if B["kalender"]["zustand"] == "fertig" and not hat_kal:
        ud = p.uni_dir()
        B["kalender"].update({"zustand": "leer", "grund": "keine_quelle" if not kal_task else "nichts_gefunden",
                              "ordner": store.rel(ud / ki.KAL_EIGEN) if ud else None})
    # course rules --------------------------------------------------------------------------------------------------
    regeln = read_json(store.system("kursregeln.json"), {}) or {}
    rk = {t.key.split(":")[1] for t in alle if t.key.startswith("kursregeln:")}
    B["kursregeln"] = block([f"kursregeln:{c}" for c in sorted(rk)],
                            {"ohne": [{"id": cid, "name": c["name"], "grund": "kein_syllabus"} for cid, c, _ in kurse
                                      if str(cid) not in rk and str(cid) not in regeln]})
    # projects (need the course rules: a final that is a group presentation is found there) ----------------------------
    gefunden = len((read_json(store.system("projekte.json"), {}) or {}).get("projekte", []))
    B["projekte"] = block([t.key for t in alle if t.key == "projekte"], {"gefunden": gefunden})
    if B["projekte"]["zustand"] == "fertig" and B["kursregeln"]["offen"]:
        B["projekte"].update({"zustand": B["kursregeln"]["zustand"], "grund": B["kursregeln"]["grund"], "offen": 1,
                              "gesamt": max(1, B["projekte"]["gesamt"])})
    # study material: counted per course (the number of chapters is only known once the files are sorted) ------------
    per: dict = {}
    for t in alle:
        part = t.key.split(":")
        if part[0] in ("lernquellen", "kapitel"):
            per.setdefault(part[1], []).append(t.key)
    lk = sorted(per)
    auf_kurse = [c for c in lk if any(k in offen for k in per[c])]
    kap_offen = sum(1 for c in lk for k in per[c] if k.startswith("kapitel:") and k in offen)
    kap_da = sum(len(list((base / "lernen" / "kapitel").glob("*.json"))) for _, _, base in kurse)
    z, g = _zustand(len(auf_kurse), laeuft, abbruch, fehl([k for c in auf_kurse for k in per[c] if k in offen]))
    ohne = []
    for cid, c, base in kurse:
        if str(cid) in auf_kurse:
            continue
        why = _lern_ohne(base)
        if why:
            ohne.append({"id": cid, "name": c["name"], "grund": why})
    B["lernen"] = {"zustand": z, "grund": g, "offen": len(auf_kurse), "gesamt": len(lk), "ohne": ohne,
                   "offen_kurse": [int(c) for c in auf_kurse],
                   "kapitel": {"offen": kap_offen, "gesamt": kap_offen + kap_da}}
    # attendance (Roll Call through Claude in Chrome) -------------------------------------------------------------------
    rel, tech = p.settings.get("releases") or {}, p.settings.get("technik") or {}
    if rel.get("attendance") is False or tech.get("chrome") is False:
        B["anwesenheit"] = {"zustand": "aus", "grund": None, "offen": 0, "gesamt": 0}
    else:
        tools = read_json(store.raw("rollcall_tools.json"), None)
        have = (read_json(store.system("anwesenheit.json"), {}) or {}).get("kurse") or {}
        ak = [t.key for t in alle if t.key.startswith("anwesenheit:")]
        auf = [k for k in ak if k.split(":")[1] not in have]          # read at least once (it is re-read after each class)
        n_auf = len(auf) if tools is not None else max(1, len(auf))    # tools unknown = no run has looked yet
        z, g = _zustand(n_auf, laeuft, abbruch, fehl(auf))
        B["anwesenheit"] = {"zustand": z, "grund": g, "offen": n_auf, "gesamt": max(len(ak), n_auf)}

    zu = [b for b in B.values() if b["zustand"] in ("laeuft", "wartet", "fehler")]
    gruende = [b["grund"] for b in zu if b["grund"]]
    e = {"fertig": not zu, "laeuft": bool(laeuft and zu), "bausteine": B,
         "grund": next((x for x in gruende if x in STOPP), None) or (gruende[0] if gruende else None),
         "erledigt": sum(1 for b in B.values() if b["zustand"] in ("fertig", "leer")),
         "gesamt": sum(1 for b in B.values() if b["zustand"] != "aus"),
         "abbruch_zeit": (ks.get("_lauf") or {}).get("zeit")}
    g = "laeuft" if e["laeuft"] else e["grund"]
    e["tun"], e["tun_en"] = TUN.get(g, TUN[None]) if zu else ("", "")
    if zu and g and g not in TUN:                   # an error we have no sentence for: show it, do not guess
        msg = next((str((ks.get(k) or {}).get("fehler") or "") for k in sorted(offen) if (ks.get(k) or {}).get("ok") is False), "")[:200]
        e["tun"] = f"Ein Schritt ist fehlgeschlagen ({g}{': ' + msg if msg else ''}). Der nächste Lauf versucht es erneut. Prüfen: syllaai doctor"
        e["tun_en"] = f"A step failed ({g}{': ' + msg if msg else ''}). The next run tries again. Check: syllaai doctor"
    return e


NAME = {"kalender": ("Schulkalender", "school calendar"), "kursregeln": ("Kursregeln", "course rules"),
        "projekte": ("Gruppenprojekte", "group projects"), "lernen": ("Lernmaterial", "study material"),
        "anwesenheit": ("Anwesenheit", "attendance")}
TUN = {"nicht_installiert": ("Claude Code fehlt auf dem Gerät, das die Läufe macht. Installieren (https://claude.com/claude-code), im Terminal „claude“ starten, /login – danach in Mr. Mackey auf „Aktualisieren“ klicken. Prüfen: syllaai doctor",
                             "Claude Code is missing on the device that does the runs. Install it (https://claude.com/claude-code), start “claude” in the Terminal, /login – then click “Refresh” in Mr. Mackey. Check: syllaai doctor"),
       "nicht_angemeldet": ("Claude Code ist nicht angemeldet. Im Terminal „claude“ starten und /login eingeben – danach in Mr. Mackey auf „Aktualisieren“ klicken. Prüfen: syllaai doctor",
                            "Claude Code is not logged in. Start “claude” in the Terminal and type /login – then click “Refresh” in Mr. Mackey. Check: syllaai doctor"),
       "limit": ("Das Nutzungslimit deines Claude-Abos ist erreicht. Mr. Mackey liest beim nächsten Lauf weiter – du musst nichts tun.",
                 "The usage limit of your Claude plan is reached. Mr. Mackey continues with the next run – nothing to do."),
       "zeit": ("Die Zeit des letzten Laufs hat nicht für alles gereicht. Der nächste Lauf liest weiter – oder jetzt auf „Aktualisieren“ klicken.",
                "The last run did not have time for everything. The next run continues – or click “Refresh” now."),
       "tagesgrenze": ("Die Tagesgrenze für die KI ist erreicht (schont dein Claude-Abo). Mr. Mackey liest morgen weiter – du musst nichts tun.",
                       "The daily ceiling for the AI is reached (it protects your Claude plan). Mr. Mackey continues tomorrow – nothing to do."),
       "chrome": ("Die Anwesenheit braucht Chrome mit der Claude-Erweiterung: Chrome öffnen, Erweiterung anmelden, in Canvas eingeloggt sein.",
                  "Attendance needs Chrome with the Claude extension: open Chrome, sign in to the extension, be logged in to Canvas."),
       "laeuft": ("Claude liest gerade deine Kurse. Das dauert beim ersten Mal 20–60 Minuten; die Seite füllt sich von selbst.",
                  "Claude is reading your courses right now. The first time takes 20–60 minutes; the page fills up by itself."),
       None: ("Wird beim nächsten Lauf gelesen – oder jetzt auf „Aktualisieren“ klicken.",
              "Will be read on the next run – or click “Refresh” now.")}


def satz(e: dict, de: bool = True) -> str:
    """One plain sentence: what is still missing and what to do."""
    i = 0 if de else 1
    offen = [NAME[k][i] for k, b in (e.get("bausteine") or {}).items() if b.get("zustand") in ("laeuft", "wartet", "fehler")]
    if not offen:
        return "alles gelesen" if de else "everything read"
    was = ("Noch nicht gelesen: " if de else "Not read yet: ") + ", ".join(offen) + ". "
    g = "laeuft" if e.get("laeuft") else e.get("grund")
    return was + TUN.get(g, TUN[None])[i]


# ------------------------------------------------------------------------------------------------------- self-check

def _c(art: str, de: str, en: str, cid=None, kurs: str | None = None) -> dict:
    return {"art": art, "key": f"check:{art}:{cid or ''}", "course_id": cid, "kurs": kurs, "text": de, "text_en": en}


def _noten_ungezaehlt(store: Store, c: dict) -> list[str]:
    """Released Canvas scores (with points) that appear nowhere in the grade calculator of this course."""
    from . import pruefung
    n = c.get("noten") or {}
    drin = {p.get("id") for t in n.get("teile", []) for p in t.get("posten", [])}
    gemeldet = {l.get("posten") for l in n.get("luecken", []) if l.get("art") == "ohne_gewicht"}
    out = []
    groups = read_json(store.raw(str(c["id"]), "assignment_groups.json"), []) or []
    for g in groups if isinstance(groups, list) else []:
        for a in g.get("assignments", []):
            s = a.get("submission") or {}
            if s.get("score") is None or not s.get("posted_at") or s.get("excused") or not (a.get("points_possible") or 0) > 0:
                continue
            if pruefung.NOT_AN_EXAM.search(a.get("name") or ""):
                continue
            if a.get("id") not in drin and a.get("name") not in gemeldet:
                out.append(a.get("name") or str(a.get("id")))
    return out


def selbstcheck(store: Store, lage: dict, setup: dict | None = None, today: date | None = None) -> list[dict]:
    """Gaps Mr. Mackey can see by itself. A block that is still being read is not a gap (the setup box shows it)."""
    from . import ki
    setup = setup or stand(store)
    B = setup["bausteine"]
    today = today or date.fromisoformat(lage.get("today") or date.today().isoformat())
    out: list[dict] = []
    done = lambda b: B.get(b, {}).get("zustand") in ("fertig", "leer")      # noqa: E731

    k = B.get("kalender", {})
    if k.get("zustand") == "leer":
        o = k.get("ordner") or "2_hochschule/<Uni>/kalender_eigen"
        out.append(_c("kalender",
                      f"Schulkalender nicht gefunden – Ferien und Prüfungswochen fehlen. Lege die Datei mit dem akademischen Kalender (PDF, Bild oder Text) in den Ordner „{o}“ im Datenordner; der nächste Lauf liest sie.",
                      f"School calendar not found – holidays and exam weeks are missing. Put the file with the academic calendar (PDF, picture or text) into the folder “{o}” in the data folder; the next run reads it."))
    elif done("kalender"):
        zr = lage.get("kalender") or []
        vor = [z for z in zr if z.get("art") in ("ferien", "pruefungen") and str(z.get("bis") or "") >= today.isoformat()]
        if zr and not vor:
            out.append(_c("kalender_alt",
                          "Der Schulkalender nennt keine kommenden Ferien oder Prüfungswochen mehr – vermutlich gibt es einen neueren Kalender.",
                          "The school calendar lists no upcoming holidays or exam weeks – there is probably a newer calendar."))
    if done("kursregeln"):
        for x in B["kursregeln"].get("ohne", []):
            out.append(_c("kein_syllabus", f"{x['name']}: kein Syllabus gefunden – Regeln, Gewichte und Prüfungen fehlen.",
                          f"{x['name']}: no syllabus found – rules, weights and exams are missing.", x["id"], x["name"]))
    if done("lernen"):
        txt = {"keine_dateien": ("keine Dateien in Canvas – kein Lernmaterial", "no files in Canvas – no study material"),
               "keine_vorlesung": ("keine Datei als Vorlesungsfolien erkannt – kein Lernmaterial", "no file recognised as lecture slides – no study material"),
               "kein_text": ("die Folien enthalten keinen lesbaren Text (nur Bilder?) – keine Lernkarten", "the slides hold no readable text (pictures only?) – no cards")}
        for x in B["lernen"].get("ohne", []):
            de, en = txt[x["grund"]]
            out.append(_c("lernen_" + x["grund"], f"{x['name']}: {de}.", f"{x['name']}: {en}.", x["id"], x["name"]))
    if done("projekte"):
        regeln = read_json(store.system("kursregeln.json"), {}) or {}
        have = {p.get("course_id") for p in (read_json(store.system("projekte.json"), {}) or {}).get("projekte", [])}
        names = {c["id"]: c["name"] for c in lage.get("courses", [])}
        for cid, teile in ki.syllabus_gruppenteile(regeln, have).items():
            if cid in names:
                t = ", ".join(f"{n} ({v:g} %)" for n, v in teile.items())
                out.append(_c("projekt_fehlt", f"{names[cid]}: Der Syllabus nennt „{t}“, aber es ist kein Projekt angelegt.",
                              f"{names[cid]}: the syllabus lists “{t}”, but no project exists.", cid, names[cid]))
    for c in lage.get("courses", []):
        lost = _noten_ungezaehlt(store, c)
        if lost:
            t = ", ".join(f"„{x}“" for x in lost[:3])
            out.append(_c("note_fehlt", f"{c['name']}: Canvas zeigt eine Note für {t}, sie ist aber im Notenrechner nicht eingerechnet.",
                          f"{c['name']}: Canvas shows a grade for {t}, but the grade calculator does not count it.", c["id"], c["name"]))
    ks = read_json(store.system("ki_state.json"), {}) or {}
    fest = [v.get("titel") or key for key, v in ks.items() if not key.startswith("_") and isinstance(v, dict)
            and v.get("ok") is False and (v.get("versuche") or 0) >= 3]
    if fest:
        t = "; ".join(fest[:3]) + (f" (+{len(fest) - 3})" if len(fest) > 3 else "")
        out.append(_c("ki_fest", f"{len(fest)} KI-Schritt(e) sind seit mindestens 3 Läufen fehlgeschlagen: {t}.",
                      f"{len(fest)} AI step(s) have failed for at least 3 runs: {t}."))
    out += sync_warnungen(store, today)
    return out


def sync_warnungen(store: Store, today: date | None = None) -> list[dict]:
    """Cloud folder: many conflict copies today, a sync jam, or two main devices."""
    from .storage import konflikte_heute, sturm, WARN_TAG
    today = today or date.today()
    out: list[dict] = []
    try:
        st = sturm(store.root)
        n = konflikte_heute(store.root)
    except OSError:
        return out
    if st:
        out.append(_c(f"sync_stau:{today.isoformat()}",
                      f"Der Cloud-Ordner hängt: {st['offen']} Doppel-Dateien liegen offen. Mr. Mackey schreibt nichts, bis 2 Stunden lang keine neue entsteht. "
                      "Prüfe auf dem Rechner, der zuletzt gelaufen ist, ob iCloud/OneDrive abgleicht (neu starten hilft oft).",
                      f"The cloud folder is stuck: {st['offen']} duplicate files are open. Mr. Mackey writes nothing until none appear for 2 hours. "
                      "Check on the computer that ran last whether iCloud/OneDrive is syncing (a restart often helps)."))
    elif n > WARN_TAG:
        out.append(_c(f"sync_konflikte:{today.isoformat()}",
                      f"Heute sind {n} Doppel-Dateien im Cloud-Ordner entstanden (normal: höchstens {WARN_TAG}). Laufen zwei Rechner gleichzeitig oder hakt der Abgleich?",
                      f"{n} duplicate files appeared in the cloud folder today (normal: at most {WARN_TAG}). Are two computers running at once, or is syncing stuck?"))
    try:
        from . import schreiber, config as cfgmod
        cfg = cfgmod.load()
        sch = schreiber.pruefen(store, (cfg.extra or {}).get("rolle", "haupt") if cfg else "zweit", uebernehmen=False)
        if sch.get("warnung"):
            out.append(_c("zwei_haupt", sch["warnung"],
                          f"Two devices are set as main device: this one and “{sch['inhaber'].get('geraet')}”. Only that one writes; this one only reads."))
    except Exception:
        pass
    return out


def kalender_ordner(ud: Path, lang: str = "en") -> Path:
    """Create the folder for the user's own calendar file (once) with a two-line note in it."""
    from . import ki
    d = ud / ki.KAL_EIGEN
    note = d / ("LIESMICH.txt" if lang == "de" else "README.txt")
    if not note.exists():
        d.mkdir(parents=True, exist_ok=True)
        note.write_text("Lege hier die Datei mit dem akademischen Kalender deiner Hochschule ab (PDF, Bild oder Text).\n"
                        "Mr. Mackey liest sie beim nächsten Lauf: Ferien, Prüfungswochen, Semesterstart.\n" if lang == "de" else
                        "Put the file with your school's academic calendar here (PDF, picture or text).\n"
                        "Mr. Mackey reads it on the next run: holidays, exam weeks, start of term.\n", encoding="utf-8")
    return d


# ------------------------------------------------------------------------------------------------- for the page

_CACHE: dict = {}


def fuer_seite(store: Store, lage: dict, ttl: float = 15.0) -> tuple[dict, list]:
    """(einrichtung, selbstcheck) for the page – current, but not recalculated on every click."""
    def mt(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0
    sig = (str(store.root), mt(store.system("ki_state.json")), mt(store.system("lage.json")), mt(store.system("lock.json")))
    hit = _CACHE.get("v")
    if hit and hit[0] == sig and time.time() - hit[1] < ttl:
        return hit[2], hit[3]
    e = stand(store)
    s = selbstcheck(store, lage, e)
    _CACHE["v"] = (sig, time.time(), e, s)
    return e, s
