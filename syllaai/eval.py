"""Eval: checks what Mr. Mackey currently says against a fixed list of confirmed cases.

The cases are the user's own, confirmed answers (deadlines, exam dates, announcements). They hold real course
data, so they live in the data folder (_system/eval_faelle.json), never in the program folder.
No AI call and no Canvas call: the eval only reads what the last run produced (lage.json, hinweise.json,
announcements.json) plus the user's ✓/✕ (erledigt.json) – i.e. exactly what the dashboard and the briefing show.
So it is free, takes a second and gives the same result every time.

Case types (field "typ"):
  frist         task_id, datum (YYYY-MM-DD), zeit (HH:MM, optional), status ("offen" | "fehlt" | "nicht_offen")
  pruefung      kurs, art, status ("offen" default | "geschrieben" | "nicht_vorgesehen" = the exam schedule does not
                list it: must not be shown as an upcoming exam), datum (YYYY-MM-DD or null = no date known yet),
                zeit (optional, text must contain it), note (optional, for "geschrieben": text must contain it)
  ankuendigung  id, wichtig (true/false), pflicht (optional true/false)
  hinweis       quelle (part of the source file name), enthaelt [..], enthaelt_nicht [..], hoechstens (optional int)
  warnung       art (e.g. "widerspruch"), kurs, enthaelt [..]      (a warning the overview must show)
  termin        kurs, datum, zeit (optional), enthaelt [..]   (a date of the exam period that is not an exam, e.g. a
                final team presentation from the exam schedule)
  note          kurs, note (number 0–20 the course grade must show; null = no grade yet)
  aufgabentext  task_id, enthaelt [..], enthaelt_nicht [..]   (the action text Mr. Mackey shows for a task)
  notenrechner  kurs + any of: sicher, max (0–20), bestehen ("offen" | "sicher" | "unmoeglich" | "fertig"),
                bestehen_rest (average needed in everything still open to pass), teil + teil_noetig (part the question
                "what do I need in …" refers to, and the grade needed there with the default assumption),
                luecken [..] / keine_luecken [..] (kinds of unknowns that must / must not be listed)
  fehlzeit      kurs + any of: stufe ("ok" | "grenze" | "ueber"), prozent, frei (days still free),
                wenn_prozent / wenn_stufe (after one more missed day)
  farbe         kurs, farbe ("#rrggbb" – the colour the course has in Canvas)
Every case also has "nr", "frage" (plain question) and "antwort" (the confirmed answer in plain words).
"""
from __future__ import annotations

import json
from pathlib import Path

DATEI = "eval_faelle.json"
NICHT_WICHTIG = {"muell", "duplikat"}


def _json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _norm(s) -> str:
    return " ".join(str(s or "").lower().split())


def _gleiche_art(a, b) -> bool:
    """The same exam although the name differs a little: the rules step names it anew on every read
    ("Mid-Term" one day, "Mid-Term Assessment" the next). Same words, or the same kind and number."""
    if _norm(a) == _norm(b):
        return True
    from . import pruefung
    ka, kb = pruefung.kind(str(a or "")), pruefung.kind(str(b or ""))
    return ka[0] is not None and ka == kb


def _texte(case: dict, text: str, was: str) -> list[str]:
    """Shared check for 'must contain / must not contain'."""
    t = _norm(text)
    fehler = [f"{was}: „{x}“ fehlt" for x in case.get("enthaelt", []) if _norm(x) not in t]
    fehler += [f"{was}: „{x}“ steht drin, sollte aber nicht" for x in case.get("enthaelt_nicht", []) if _norm(x) in t]
    return fehler


def _frist(case, lage, done, **_):
    task = next((t for t in lage.get("tasks", []) if t.get("id") == case["task_id"]), None)
    soll = case.get("status", "offen")
    mark = (done.get(f"task:{case['task_id']}") or {}).get("status")      # ✓/✕: the user sees it as dealt with
    if task is None or mark:
        ist = f"abgehakt ({mark})" if mark else "nicht in der offenen Liste"
        return ([] if soll == "nicht_offen" else ["steht nicht in der Liste der offenen Aufgaben"]), ist
    due = str(task.get("due") or "")
    ist = f"{due[:10]} {due[11:16]}".strip() + (" · fehlt laut Canvas" if task.get("missing") else " · offen")
    if soll == "nicht_offen":
        return ["steht noch als offen in der Liste, ist aber erledigt"], ist
    fehler = []
    if case.get("datum") and due[:10] != case["datum"]:
        fehler.append(f"Datum {due[:10] or '–'} statt {case['datum']}")
    if case.get("zeit") and due[11:16] != case["zeit"]:
        fehler.append(f"Uhrzeit {due[11:16] or '–'} statt {case['zeit']}")
    if soll == "fehlt" and not task.get("missing"):
        fehler.append("nicht als fehlend markiert")
    if soll == "offen" and task.get("missing"):
        fehler.append("als fehlend markiert, ist aber nur offen")
    return fehler, ist


def _pruefung(case, lage, **_):
    kurs = next((c for c in lage.get("courses", []) if _norm(c.get("name")) == _norm(case["kurs"])), {})
    im_kurs = [e for e in lage.get("exams", []) if _norm(e.get("course")) == _norm(case["kurs"])]
    # the exact name wins; only when no exam of the course has it, the kind decides (renamed by the rules step)
    genau = any(_norm(e.get("art")) == _norm(case["art"]) for e in im_kurs + list(kurs.get("exams", [])))
    passt = (lambda e: _norm(e.get("art")) == _norm(case["art"])) if genau else (lambda e: _gleiche_art(e.get("art"), case["art"]))
    treffer = [e for e in im_kurs if passt(e)]
    if case.get("status") == "geschrieben":          # must be off the upcoming list and shown as written on the course page
        alt = [e for e in kurs.get("exams", []) if passt(e) and e.get("geschrieben")]
        ist = (", ".join(f"geschrieben am {e.get('datum') or '?'}" + (f", Note {e['note']}" if e.get("note") else "") for e in alt)
               or ("steht als kommende Prüfung drin: " + ", ".join(str(e.get("datum")) for e in treffer) if treffer else "nicht vorhanden"))
        fehler = []
        if treffer:
            fehler.append("wird noch als kommende Prüfung gezeigt")
        if not alt:
            fehler.append("nicht als geschrieben erkannt")
        elif case.get("datum") and not any(e.get("datum") == case["datum"] for e in alt):
            fehler.append(f"Datum {alt[0].get('datum') or '–'} statt {case['datum']}")
        elif case.get("note") and not any(_norm(str(case["note"]).replace(",", ".")) in _norm(e.get("note")) for e in alt):
            fehler.append(f"Note {alt[0].get('note') or '–'} statt {case['note']}")
        return fehler, ist
    if case.get("status") == "nicht_vorgesehen":
        if treffer:
            return ["wird als kommende Prüfung gezeigt, ist laut Prüfungsplan aber nicht vorgesehen"], \
                ", ".join(("ca. " if e.get("ungefaehr") else "") + str(e.get("datum")) for e in treffer)
        return [], "nicht als Prüfung gezeigt"
    if not treffer:
        return ["Prüfung wird gar nicht angezeigt"], "nicht vorhanden"
    fest = [e for e in treffer if not e.get("ungefaehr")]
    ist = ", ".join((("ca. " if e.get("ungefaehr") else "") + str(e.get("datum")) + (f" {e['zeit']}" if e.get("zeit") else ""))
                    for e in treffer)
    soll = case.get("datum")
    fehler = []
    if soll is None:
        if fest:
            fehler.append(f"nennt ein festes Datum ({fest[0].get('datum')}), es ist aber noch keines bekannt")
    else:
        daten = sorted({e.get("datum") for e in fest})
        if daten != [soll]:
            fehler.append(f"zeigt {', '.join(daten) if daten else 'kein festes Datum'} statt nur {soll}")
        elif case.get("zeit") and not any(_norm(case["zeit"]) in _norm(e.get("zeit")) for e in fest):
            fehler.append(f"Uhrzeit {fest[0].get('zeit') or '–'} statt {case['zeit']}")
    return fehler, ist


def _ankuendigung(case, ann, **_):
    a = next((x for x in ann if x.get("id") == case["id"]), None)
    if a is None:
        return ["Ankündigung ist nicht erfasst"], "nicht vorhanden"
    wichtig = a.get("fach") not in NICHT_WICHTIG
    ist = ("wichtig" if wichtig else "unwichtig") + (" · Pflicht" if a.get("pflicht") else "") + f" ({a.get('fach')})"
    fehler = []
    if wichtig != bool(case.get("wichtig")):
        fehler.append(f"als {'wichtig' if wichtig else 'unwichtig'} eingestuft, richtig wäre "
                      f"{'wichtig' if case.get('wichtig') else 'unwichtig'}")
    if "pflicht" in case and bool(a.get("pflicht")) != bool(case["pflicht"]):
        fehler.append("als Pflicht markiert, ist aber keine" if a.get("pflicht") else "nicht als Pflicht markiert")
    return fehler, ist


def _hinweis(case, hinweise, **_):
    q = _norm(case["quelle"])
    treffer = [h for h in hinweise if q in _norm(h.get("quelle"))]
    if not treffer:
        return ["kein Hinweis zu dieser Ankündigung erkannt"], "kein Hinweis"
    text = " | ".join(str(h.get("text") or "") for h in treffer)
    fehler = _texte(case, text, "Hinweis")
    if case.get("hoechstens") and len(treffer) > case["hoechstens"]:
        fehler.append(f"{len(treffer)}-mal gemeldet statt höchstens {case['hoechstens']}-mal")
    return fehler, text


def _aufgabentext(case, lage, **_):
    task = next((t for t in lage.get("tasks", []) if t.get("id") == case["task_id"]), None)
    if task is None:
        return ["Aufgabe steht nicht in der Liste"], "nicht vorhanden"
    text = str(task.get("action") or "")
    return _texte(case, text, "Aufgabentext"), text


def _warnung(case, lage, done, **_):
    treffer = [w for w in lage.get("warnings", []) if w.get("art") == case["art"]
               and (not case.get("kurs") or _norm(w.get("course")) == _norm(case["kurs"]))]
    if not treffer:
        return ["keine solche Warnung in der Übersicht"], "keine Warnung"
    text = " | ".join(str(w.get("title") or "") for w in treffer)
    return _texte(case, text, "Warnung"), text


def _termin(case, lage, **_):
    im_kurs = [x for x in lage.get("termine") or [] if _norm(x.get("course")) == _norm(case["kurs"])]
    if not im_kurs:
        return ["kein Termin für diesen Kurs"], "kein Termin"
    ist = " | ".join(f"{x.get('datum')} {x.get('zeit') or ''} {x.get('text') or ''}".strip() for x in im_kurs)
    treffer = [x for x in im_kurs if x.get("datum") == case.get("datum")]
    if not treffer:
        return [f"kein Termin am {case.get('datum')}"], ist
    fehler = []
    if case.get("zeit") and not any(_norm(case["zeit"]) in _norm(x.get("zeit")) for x in treffer):
        fehler.append(f"Uhrzeit {treffer[0].get('zeit') or '–'} statt {case['zeit']}")
    return fehler + _texte(case, " | ".join(str(x.get("text") or "") for x in treffer), "Termin"), ist


def _note(case, lage, **_):
    kurs = next((c for c in lage.get("courses", []) if _norm(c.get("name")) == _norm(case["kurs"])), None)
    if kurs is None:
        return ["Kurs nicht gefunden"], "nicht vorhanden"
    ist, soll = kurs.get("grade20"), case.get("note")
    basis = "; ".join("{} {:g}/{:g}".format(p["name"], p["score"], p["points"]) for p in kurs.get("grade_parts", []))
    shown = "keine Note" if ist is None else f"{ist} / 20 ({basis})"
    if soll is None:
        return ([] if ist is None else ["zeigt eine Note, obwohl noch keine freigegeben ist"]), shown
    if ist is None or abs(float(ist) - float(soll)) > 0.06:
        return [f"Note {ist if ist is not None else '–'} statt {soll}"], shown
    return [], shown


def _notenrechner(case, lage, **_):
    kurs = next((c for c in lage.get("courses", []) if _norm(c.get("name")) == _norm(case["kurs"])), None)
    if kurs is None:
        return ["Kurs nicht gefunden"], "nicht vorhanden"
    n = kurs.get("noten") or {}
    if not n.get("teile"):
        return ["kein Notenrechner für diesen Kurs (Gewichte fehlen)"], "nicht berechenbar"
    z = next((q for q in n.get("ziele", []) if q.get("ziel") == 10.0), {})
    f = next((q for q in n.get("fokus_ziele", []) if q.get("ziel") == 10.0), {})
    teil = n["teile"][n["fokus"]]["name"] if n.get("fokus") is not None else None
    arten = [l.get("art") for l in n.get("luecken", [])]
    ist = (f"sicher {n.get('sicher20')} · höchstens {n.get('max20')} · Bestehen: {z.get('status')}"
           + (f", im Rest Ø {z.get('noetig20')}" if z.get("status") == "offen" else "")
           + (f" · in „{teil}“ mind. {f.get('noetig20')}" if teil and f.get("status") == "offen" else "")
           + (f" · unbekannt: {', '.join(arten)}" if arten else ""))
    fehler = []

    def zahl(feld, wert, was):
        if feld in case and (wert is None or case[feld] is None or abs(float(wert) - float(case[feld])) > 0.06) and wert != case[feld]:
            fehler.append(f"{was} {wert if wert is not None else '–'} statt {case[feld]}")
    zahl("sicher", n.get("sicher20"), "sicher")
    zahl("max", n.get("max20"), "höchstens")
    zahl("bestehen_rest", z.get("noetig20") if z.get("status") == "offen" else None, "nötiger Schnitt im Rest")
    zahl("teil_noetig", f.get("noetig20") if f.get("status") == "offen" else None, "nötig im Teil")
    if "bestehen" in case and z.get("status") != case["bestehen"]:
        fehler.append(f"Bestehen „{z.get('status')}“ statt „{case['bestehen']}“")
    if "teil" in case and _norm(case["teil"]) not in _norm(teil):
        fehler.append(f"rechnet für „{teil or '–'}“ statt „{case['teil']}“")
    fehler += [f"Hinweis „{a}“ fehlt" for a in case.get("luecken", []) if a not in arten]
    fehler += [f"Hinweis „{a}“ steht drin, sollte aber nicht" for a in case.get("keine_luecken", []) if a in arten]
    return fehler, ist


def _fehlzeit(case, lage, **_):
    kurs = next((c for c in lage.get("courses", []) if _norm(c.get("name")) == _norm(case["kurs"])), None)
    if kurs is None:
        return ["Kurs nicht gefunden"], "nicht vorhanden"
    f = kurs.get("fehlzeit")
    if not f:
        return ["keine Fehlzeit für diesen Kurs (Anwesenheit nicht gemessen)"], "nicht gemessen"
    w = f.get("wenn") or {}
    ist = (f"{f['pct']} % · {f['stufe']} · {f['frei']} frei" + (f" · noch ein Fehltag: {w['pct']} % ({w['stufe']})" if w else ""))
    fehler = []
    for feld, wert, was in (("stufe", f["stufe"], "Stufe"), ("frei", f["frei"], "freie Fehltage"), ("wenn_stufe", w.get("stufe"), "Stufe nach einem weiteren Fehltag")):
        if feld in case and wert != case[feld]:
            fehler.append(f"{was} „{wert}“ statt „{case[feld]}“")
    for feld, wert, was in (("prozent", f["pct"], "Fehlzeit"), ("wenn_prozent", w.get("pct"), "Fehlzeit nach einem weiteren Fehltag")):
        if feld in case and (wert is None or abs(float(wert) - float(case[feld])) > 0.06):
            fehler.append(f"{was} {wert if wert is not None else '–'} % statt {case[feld]} %")
    return fehler, ist


def _farbe(case, lage, **_):
    kurs = next((c for c in lage.get("courses", []) if _norm(c.get("name")) == _norm(case["kurs"])), None)
    if kurs is None:
        return ["Kurs nicht gefunden"], "nicht vorhanden"
    ist = f"{kurs.get('color') or 'keine Farbe'}" + (" (aus Canvas)" if kurs.get("color_src") == "canvas" else " (selbst vergeben)")
    fehler = []
    if _norm(kurs.get("color")) != _norm(case.get("farbe")):
        fehler.append(f"Farbe {kurs.get('color') or '–'} statt {case.get('farbe')}")
    elif kurs.get("color_src") != "canvas":
        fehler.append("Farbe stimmt, kommt aber nicht aus Canvas")
    return fehler, ist


PRUEFER = {"termin": _termin, "farbe": _farbe, "fehlzeit": _fehlzeit, "notenrechner": _notenrechner, "frist": _frist, "pruefung": _pruefung, "ankuendigung": _ankuendigung, "hinweis": _hinweis,
           "aufgabentext": _aufgabentext, "warnung": _warnung, "note": _note}


def run(data_path: Path, datei: str | None = None) -> dict:
    """Run all cases. Returns {"gesamt", "richtig", "quote", "stand", "ergebnisse": [...]}."""
    sysdir = Path(data_path) / "_system"
    p = Path(datei) if datei else sysdir / DATEI
    faelle = _json(p, None)
    if faelle is None:
        raise FileNotFoundError(f"Keine Testfälle gefunden: {p}")
    faelle = faelle.get("faelle", []) if isinstance(faelle, dict) else faelle
    lage = _json(sysdir / "lage.json", {})
    daten = {"lage": lage, "ann": _json(sysdir / "announcements.json", []),
             "hinweise": (_json(sysdir / "hinweise.json", {}) or {}).get("liste", []),
             "done": _json(Path(data_path) / "4_student" / "erledigt.json", {}) or {}}
    ergebnisse = []
    for c in faelle:
        pruefer = PRUEFER.get(c.get("typ"))
        try:
            fehler, ist = pruefer(c, **daten) if pruefer else ([f"unbekannter Typ {c.get('typ')}"], "")
        except (KeyError, TypeError) as e:
            fehler, ist = [f"Testfall unvollständig: {e}"], ""
        ergebnisse.append({"nr": c.get("nr"), "frage": c.get("frage", ""), "soll": c.get("antwort", ""),
                           "ist": ist, "ok": not fehler, "fehler": fehler})
    richtig = sum(1 for e in ergebnisse if e["ok"])
    return {"gesamt": len(ergebnisse), "richtig": richtig,
            "quote": round(100 * richtig / len(ergebnisse)) if ergebnisse else 0,
            "stand": lage.get("generated", ""), "ergebnisse": ergebnisse}


def bericht(rep: dict) -> str:
    z = [f"Mr. Mackey Eval – Stand der Daten: {str(rep['stand'])[:16].replace('T', ' ') or 'unbekannt'}",
         f"Trefferquote: {rep['quote']} %  ({rep['richtig']} von {rep['gesamt']} richtig)", ""]
    falsch = [e for e in rep["ergebnisse"] if not e["ok"]]
    if not falsch:
        z.append("Keine Fehler.")
    else:
        z.append(f"Fehler ({len(falsch)}):")
        for e in falsch:
            z.append(f"  ✗ Fall {e['nr']}: {e['frage']}")
            z.append(f"      Richtig:    {e['soll']}")
            z.append(f"      Mr. Mackey: {e['ist']}")
            for f in e["fehler"]:
                z.append(f"      Problem:    {f}")
    return "\n".join(z)
