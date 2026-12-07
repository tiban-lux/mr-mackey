"""Context page for the user's own Claude: <data folder>/CLAUDE.md

Claude Code loads CLAUDE.md automatically when started in (or below) the data folder. So the user's Claude
always knows where everything is, the current situation and where work stopped – on every device
(the folder syncs via the cloud).

Two parts:
- AUTO (between the markers): rewritten by the software on every run – map, situation, open questions, AI status.
- ARBEITSSTAND (below): written by Claude/the user – where we stopped, what comes next. Never touched by the software.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from . import lernen
from .storage import Store, atomic_write, read_json

START, END = "<!-- SYLLAAI:AUTO:START -->", "<!-- SYLLAAI:AUTO:END -->"

MANUAL_DEFAULT = """## Arbeitsstand (pflegt Claude – die Software ändert diesen Teil nie)

Am Ende jeder Sitzung hier kurz eintragen: Datum · was gemacht · wo aufgehört · als Nächstes.

- (noch nichts)
"""


def _auto(store: Store) -> str:
    lage = read_json(store.system("lage.json"), {}) or {}
    done = read_json(store.student("erledigt.json"), {}) or {}
    last = read_json(store.system("letzter_lauf.json"), {}) or {}
    today = date.today()
    L = [START, "# Mr. Mackey – Kontext für Claude", "",
         f"_Automatisch erzeugt {datetime.now():%d.%m.%Y %H:%M} · nicht von Hand ändern (wird überschrieben)._", "",
         "## Was das ist",
         "Persönlicher Studienassistent. Die Software holt Canvas-Daten in diesen Ordner und rechnet; Claude (du) liest und versteht.",
         "Programm: `syllaai app` (Dashboard http://127.0.0.1:8765) · `syllaai run` (Lauf) · `syllaai status` · `syllaai ki --plan`.",
         "Neue Version: kommt von selbst (die App prüft regelmäßig). Sofort aktualisieren: `syllaai update` im Terminal ausführen.", "",
         "## Wo liegt was",
         "| Ort | Inhalt |", "|---|---|",
         "| `3_kurse/<Kurs>/` | syllabus.md, aufgaben.md, kursprofil.md, `dateien/` (alle Folien als Volltext), `ankuendigungen/`, `lernen/` (Kurzfassungen, Karten) |",
         "| `2_hochschule/<Uni>/` | Student Guide, `kalender.json` (Ferien, Prüfungswochen), `pruefungsplan.json` (amtlicher Prüfungsplan der Schule, falls vorhanden – gilt vor Canvas-Kalender und Syllabus) |",
         "| `4_student/` | profil.md, `erledigt.json` (✓/✕ des Nutzers), `lernfortschritt.json`, lernprofil.md |",
         "| `_system/` | lage.json (alles berechnet), kursregeln.json, handlungen.json, projekte.json, anwesenheit.json, ki_state.json, ki_log.jsonl |",
         "| `briefings/` | ein Briefing pro Tag |", "",
         "## Regeln für Claude",
         "- Erledigtes nicht erneut vorschlagen: `4_student/erledigt.json` (Schlüssel `task:<id>`, `proj:<projekt>:<schritt>`, "
         "`exam:<kurs-id>:<art>` bzw. bei zwei gleichnamigen Prüfungen `exam:<kurs-id>:<art>:<datum>`, `frage:<projekt>:<text>`).",
         "- Wenn ihr an einem Projekt arbeitet: erledigte Schritte dort als `{\"status\": \"erledigt\", \"zeit\": …, \"text\": …}` eintragen.",
         "- Was außerhalb von Canvas passiert ist, sofort dort eintragen – mit Beleg im Text: Abgabe per Mail (`task:<id>`), "
         "Prüfung geschrieben oder Termin gilt nicht (`exam:…`, „verworfen“), offene Frage geklärt (`frage:…`). "
         "Einen vorhandenen Eintrag mit Beleg nie durch einen kürzeren ersetzen.",
         "- Zahlen/Termine immer aus diesen Dateien, nie raten. Fehlt etwas: sagen, dass es fehlt.",
         "- Am Ende einer Sitzung den Abschnitt „Arbeitsstand“ unten aktualisieren.", ""]

    # situation -----------------------------------------------------------------------------------
    L += ["## Lage jetzt", ""]
    if last:
        L.append(f"- Letzter Lauf: {str(last.get('ende', ''))[:16].replace('T', ' ')} auf {last.get('geraet', '?')} – "
                 + ("ok" if last.get("ok") else f"FEHLER: {last.get('fehler')}"))
    open_t = [t for t in lage.get("tasks", []) if not done.get(f"task:{t['id']}")]
    nxt = sorted((t for t in open_t if t.get("due")), key=lambda t: t["due"])[:6]
    if nxt:
        L += ["- Nächste Fristen:"] + [f"  - {t['due'][:10]} · {t['course']}: {t['action']}" for t in nxt]
    nodate = [t for t in open_t if t.get("undated")]
    if nodate:
        L += ["- Ohne Frist in Canvas, zählt aber für die Note:"] + [f"  - {t['course']}: {t['action']}" for t in nodate]
    miss = [t for t in open_t if t.get("missing")]
    if miss:
        L += ["- Laut Canvas fehlend:"] + [f"  - {t['course']}: {t['action']}" for t in miss]
    ex = [e for e in lage.get("exams", []) if e.get("datum") and date.fromisoformat(e["datum"]) >= today]
    if ex:
        L += ["- Prüfungen:"] + [f"  - {e['datum']}{' (ca.)' if e.get('ungefaehr') else ''}{' ' + e['zeit'] if e.get('zeit') and (e.get('quelle') or e.get('zeit_quelle')) else ''}"
                                 f"{' (' + e['quelle_text'] + ')' if e.get('quelle_text') else ''} · {e['course']}: {e['art']} – {e.get('format') or ''}" for e in ex]
    tm = [x for x in lage.get("termine") or [] if x.get("datum") and date.fromisoformat(x["datum"]) >= today]
    if tm:
        L += ["- Weitere Termine der Prüfungszeit (keine Prüfung zum Lernen):"] + [
            f"  - {x['datum']}{' ' + x['zeit'] if x.get('zeit') else ''} · {x['course']}: {x['text']} "
            f"({'laut Prüfungsplan' if x.get('quelle') == 'pruefungsplan' else 'laut Canvas-Kalender'})" for x in tm]
    pp = lage.get("pruefungsplan") or {}
    if pp.get("quellen"):
        L.append(f"- Amtlicher Prüfungsplan: `{pp['quellen'][0]}` (Stand {pp.get('stand')}, Jahrgang {pp.get('jahrgang') or 'ohne Abschnitte'}) – "
                 "gilt vor Canvas-Kalender und Syllabus; Abweichungen stehen unter „Offene Fragen“.")
    wrote = [(c["name"], e) for c in lage.get("courses", []) for e in c.get("exams", []) if e.get("geschrieben")]
    if wrote:
        L += ["- Schon geschrieben (laut Canvas):"] + [
            f"  - {e.get('datum') or '?'} · {n}: {e['art']}" + (f" – Note {e['note']}" if e.get("note") else " – Note noch nicht freigegeben")
            for n, e in wrote]
    noten = [f"  - {c['name']}: {c['grade20']} / 20 (aus: " + "; ".join("{} {:g}/{:g}".format(p["name"], p["score"], p["points"]) for p in c.get("grade_parts", [])) + ")"
             for c in lage.get("courses", []) if c.get("grade20") is not None]
    if noten:
        L += ["- Noten bisher (gewichtet, nur freigegebene):"] + noten
    from . import noten as notenmod
    rech = []
    for c in lage.get("courses", []):
        satz = notenmod.satz(c)
        n = c.get("noten") or {}
        if satz:
            rech.append(f"  - {c['name']}: sicher {n['sicher20']:g} · höchstens {n['max20']:g} · {satz}")
        rech += [f"    - unklar: {notenmod.luecke_text(l)}" for l in n.get("luecken", [])]
    if rech:
        L += ["- Notenrechner (0–20, bestanden ab 10; „sicher“ = wenn alles Offene 0 wäre):"] + rech
    from . import fehlzeit
    fz = [c for c in lage.get("courses", []) if c.get("fehlzeit")]
    if fz:                                           # three levels – "exactly at the limit" is not a problem yet
        order = {"ueber": 0, "grenze": 1, "ok": 2}
        L += ["- Fehlzeit (erlaubt bis 15 %; „an der Grenze“ = kein Fehltag mehr frei, aber noch kein Problem):"] + [
            "  - " + fehlzeit.satz(c["name"], c["fehlzeit"]) for c in sorted(fz, key=lambda c: (order[c["fehlzeit"]["stufe"]], -c["fehlzeit"]["pct"]))]
    prog = lernen.progress(store)
    rows = []
    for cid, ls in lernen.load_all(store).items():
        cards = [k for ch in ls["kapitel"] for k in ch.get("karten", [])]
        r = sum(min((prog["karten"].get(k["id"]) or {}).get("box", 0), 4) / 4 for k in cards) / len(cards) if cards else 0
        rows.append(f"  - {ls['kurs']}: {round(r * 100)} % ({len(ls['kapitel'])} Kapitel)")
    if rows:
        L += ["- Lern-Bereitschaft:"] + rows
    from . import projekte
    pr = projekte.laden(store)["projekte"]
    if pr:
        L.append("- Gruppenprojekte:")
        for p in pr:
            steps = p.get("schritte", [])
            ok = sum(1 for s in steps if (done.get(f"proj:{p['id']}:{s['id']}") or {}).get("status") == "erledigt")
            nxt_s = next((s["text"] for s in steps if not done.get(f"proj:{p['id']}:{s['id']}")), "–")
            L.append(f"  - {p['titel']} (Frist {str(p.get('frist', ''))[:10]}): {ok}/{len(steps)} Schritte · nächster: {nxt_s}")
    # open questions + AI status ------------------------------------------------------------------
    qs = []
    for w in lage.get("warnings", []):               # two sources disagree (e.g. a class date on a day without class)
        if w.get("type") == "hinweis" and w.get("art") == "widerspruch" and not done.get(f"w:hinweis:{w.get('course', '')}:{w.get('title', '')}"):
            qs.append("Widerspruch: " + w["title"])
    for p in pr:
        for u in projekte.offene_fragen(p, done):
            qs.append(f"{p['titel']}: {u}")
    try:
        from . import ki
        ks = ki.status(store)
        if not ks.get("claude"):
            qs.append("Claude Code nicht gefunden – KI-Schritte ruhen")
        qs += [f"KI-Schritt fehlgeschlagen: {f['titel']} ({f.get('art')}: {str(f.get('fehler'))[:120]})" for f in ks.get("fehlgeschlagen", [])]
    except Exception:
        pass
    e = lage.get("einrichtung") or {}
    if e and not e.get("fertig"):
        from . import einrichtung
        qs.insert(0, "Einrichtung nicht fertig: " + einrichtung.satz(e, True))
    qs += ["Selbst-Check: " + c["text"] for c in lage.get("selbstcheck") or [] if not done.get(c["key"])]
    if qs:
        L += ["", "## Offene Fragen / Lücken"] + [f"- {q}" for q in qs[:15]]
    L += ["", END]
    return "\n".join(L)


def write(store: Store) -> None:
    path = store.root / "CLAUDE.md"
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if START in old and END in old:
        manual = old.split(END, 1)[1].lstrip("\n") or MANUAL_DEFAULT
    else:
        manual = (old.strip() + "\n\n" if old.strip() else "") + MANUAL_DEFAULT   # keep anything the user wrote before
    atomic_write(path, _auto(store) + "\n\n" + manual)
