"""The school's official exam schedule – its own source, ranked above the Canvas calendar and the syllabus.

Found 07.12.2026 in real data: the schedule for the January exams had been in the data folder for days (a file of the
info course), but nothing read it. Exams came from the syllabus (read by the AI step) with a date guessed from the exam
weeks; a final that the schedule replaces by a hand-in was still shown as an exam "ca. 11.01.", a final presentation
stood on the syllabus day although the school had moved it a week earlier.

What this module does – without any AI, so it costs nothing and gives the same answer every time:
- find the schedule files among the extracted files of the info course (by name, then by content)
- read every line "date · time · course (kind)" in both layouts (one line per entry, or one piece per line as PDFs give it)
- keep the section of the user's own year group (derived, never built in)
- match every entry to one of the user's courses by name, tolerant of spelling ("Organisation and Behaviour" =
  "Organization and Behavior"); an entry that fits no course or two courses is left open – shown as a question
- merge with the syllabus exams and the Canvas calendar in a fixed order: schedule > Canvas calendar > syllabus.
  Where the sources disagree, the higher one is shown and the difference is named.

A layout this reader does not understand yields no entries – then everything stays as it was (nothing is guessed).
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from . import pruefung
from .storage import Store, read_json, write_json

DATEI = "pruefungsplan.json"

MONATE = {m: i + 1 for i, names in enumerate((
    ("jan", "january", "januar", "janvier"), ("feb", "february", "februar", "février", "fevrier"),
    ("mar", "march", "märz", "maerz", "mars"), ("apr", "april", "avril"), ("may", "mai"), ("jun", "june", "juni", "juin"),
    ("jul", "july", "juli", "juillet"), ("aug", "august", "août", "aout"), ("sep", "sept", "september", "septembre"),
    ("oct", "october", "okt", "oktober", "octobre"), ("nov", "november", "novembre"),
    ("dec", "december", "dez", "dezember", "décembre", "decembre"))) for m in names}

PLAN_NAME = re.compile(r"(?i)exam|assessment|pr(ü|ue)fung|klausur|examen")
_TAGE = r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun|montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag)[a-z]*\.?,?\s+)?"
_WORT = r"([A-Za-zäöüéûÄÖÜ]{3,10})"
D_TAG_MONAT = re.compile(rf"(?i)^\s*{_TAGE}(\d{{1,2}})(?:st|nd|rd|th|er)?\.?\s+{_WORT}\.?,?(?:\s+(\d{{4}}))?(?![A-Za-z0-9])")
D_MONAT_TAG = re.compile(rf"(?i)^\s*{_TAGE}{_WORT}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?(?:\s+(\d{{4}}))?(?![A-Za-z0-9:.])")
D_ZAHLEN = re.compile(rf"(?i)^\s*{_TAGE}(\d{{1,2}})[./](\d{{1,2}})(?:[./](\d{{4}}|\d{{2}}))?\.?(?![\d:])")
ZEIT = re.compile(r"^\s*(\d{1,2})[:.h](\d{2})\s*(?:h|uhr)?(?:\s*(?:[–—-]|to|bis)\s*(\d{1,2})[:.h](\d{2})\s*(?:h|uhr)?)?(?![\d])", re.I)
JAHRGANG = re.compile(r"(?i)^\s*(?:[A-Za-z]{2,12}[\s\-]?\d{1,2}[A-Za-z]?|(?:year|jahrgang|jahr|semester|bachelor|master|class|klasse|ann[ée]e|promotion|cohort)\s*\d{1,2}\b.{0,12})\s*:?\s*$")

KEIN = re.compile(r"(?i)\bno\s+(exam|assessment|test)|\bkein(e|en)?\s+(pr(ü|ue)fung|klausur|termin)|pas d.examen|pr(ü|ue)fungsfrei")
ABGABE = re.compile(r"(?i)submission|submit|hand[\s-]?in|upload|abgabe|einreich|deadline|remise|d[ée]p[ôo]t")
PRAES = re.compile(r"(?i)presentation|pr(ä|ae)sentation|pr[ée]sentation|pitch|defen[cs]e|soutenance")
PRUEF = re.compile(r"(?i)\bexam|examination|\btest\b|klausur|pr(ü|ue)fung|\bquiz|written|oral|examen|m(ü|ue)ndlich|schriftlich")
NACH = re.compile(r"(?i)retake|resit|re-sit|nachpr|wiederhol|rattrapage|make[\s-]?up")

_STOP = {"and", "und", "the", "for", "of", "in", "to", "a", "an", "für", "fuer", "der", "die", "das", "et", "de", "la", "le", "des", "with", "mit"}
_SCHREIB = ((r"isation", "ization"), (r"is(e|ing|ed)\b", r"iz\1"), (r"our\b", "or"), (r"ours\b", "ors"), (r"programme", "program"),
            (r"centre", "center"), (r"analys", "analyz"), (r"&", " and "))


def woerter(s: str | None) -> list[str]:
    """Words of a course name, spelled one way (British = American) and without filler words."""
    s = (s or "").lower()
    for a, b in _SCHREIB:
        s = re.sub(a, b, s)
    return [w for w in re.findall(r"[a-z0-9äöüßéèêàç]+", s) if w not in _STOP]


def art_von(text: str | None) -> str:
    """'kein_termin' | 'abgabe' | 'praesentation' | 'pruefung' | 'unbekannt' – from the words of an entry or event title."""
    t = text or ""
    if KEIN.search(t):
        return "kein_termin"
    if ABGABE.search(t):
        return "abgabe"
    if PRAES.search(t):
        return "praesentation"
    if PRUEF.search(t):
        return "pruefung"
    return "unbekannt"


def _datum(line: str):
    """(day, month, year | None, rest of the line) when the line starts with a date."""
    m = D_TAG_MONAT.match(line)
    if m and MONATE.get(m.group(2).lower()):
        return int(m.group(1)), MONATE[m.group(2).lower()], int(m.group(3)) if m.group(3) else None, line[m.end():]
    m = D_MONAT_TAG.match(line)
    if m and MONATE.get(m.group(1).lower()):
        return int(m.group(2)), MONATE[m.group(1).lower()], int(m.group(3)) if m.group(3) else None, line[m.end():]
    m = D_ZAHLEN.match(line)
    if m and 1 <= int(m.group(2)) <= 12 and 1 <= int(m.group(1)) <= 31:
        y = m.group(3)
        return int(m.group(1)), int(m.group(2)), (int(y) + 2000 if y and len(y) == 2 else int(y) if y else None), line[m.end():]
    return None


def _kopf(text: str) -> tuple[dict, str]:
    meta = {}
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            for ln in parts[1].splitlines():
                k, _, v = ln.partition(":")
                if v:
                    meta[k.strip()] = v.strip().strip('"')
            return meta, parts[2]
    return meta, text


def _jahr(tag: int, monat: int, jahr: int | None, hinweise: list[tuple[int, int]], basis: date | None) -> date | None:
    """The year of an entry: written in the entry, else the year the heading names for that month ("January 2027"),
    else the first such day after the file was uploaded. None when nothing tells – then the entry is dropped."""
    try:
        if jahr:
            return date(jahr, monat, tag)
        for m, y in hinweise:
            if m == monat:
                return date(y, monat, tag)
        if hinweise and basis is None:
            return date(hinweise[0][1], monat, tag)
        if basis:
            for y in (basis.year, basis.year + 1):
                d = date(y, monat, tag)
                if d >= basis - timedelta(days=30):
                    return d
    except ValueError:
        return None
    return None


def lies_text(text: str, dateiname: str = "") -> list[dict]:
    """All dated entries of one schedule text: [{jahrgang, datum, zeit, bis, text}] in the order of the file."""
    meta, body = _kopf(text)
    basis = None
    for cand in (meta.get("geaendert"), dateiname[:10]):
        try:
            basis = date.fromisoformat(str(cand or "")[:10])
            break
        except ValueError:
            continue
    kopf = f"{meta.get('datei', '')}\n{dateiname}\n{body[:1500]}"
    hinweise = [(MONATE[m.group(1).lower()], int(m.group(2))) for m in re.finditer(r"([A-Za-zäéû]{3,10})\.?\s+(20\d{2})\b", kopf)
                if MONATE.get(m.group(1).lower())]
    out, jahrgang, cur = [], None, None

    def fertig():
        nonlocal cur
        if cur and cur["text"]:
            out.append(cur)
        cur = None

    for raw in body.splitlines():
        line = raw.replace(" ", " ").replace("\t", "  ").strip()
        if not line or line.startswith("#"):
            continue
        d = _datum(line)
        if d:
            fertig()
            tag = _jahr(d[0], d[1], d[2], hinweise, basis)
            if not tag:
                continue
            cur = {"jahrgang": jahrgang, "datum": tag.isoformat(), "zeit": None, "bis": None, "text": ""}
            line = d[3].strip(" \t–—-·|:,")
            if not line:
                continue
        elif cur is None or cur["text"]:
            if JAHRGANG.match(line) and len(line) <= 30:      # a new section: the entries below belong to this year group
                fertig()
                jahrgang = line.strip(" :")
            continue                                          # anything else between entries is not part of the table
        if cur["zeit"] is None:
            z = ZEIT.match(line)
            if z:
                cur["zeit"] = f"{int(z.group(1)):02d}:{z.group(2)}"
                if z.group(3):
                    cur["bis"] = f"{int(z.group(3)):02d}:{z.group(4)}"
                line = line[z.end():].strip(" \t–—-·|:,")
        if line:
            cur["text"] = re.sub(r"\s+", " ", line)
    fertig()
    return out


def kandidaten(ud: Path) -> list[Path]:
    """Extracted files of the school folder that may be an exam schedule (by name; the content decides later)."""
    return sorted((f for f in Path(ud).rglob("dateien/*.md") if PLAN_NAME.search(f.name)), key=lambda f: f.name.lower())


def zuordnen(kurs_text: str, kurse: dict) -> tuple[int | None, str]:
    """(course id, leftover words) for the course an entry names, or (None, reason) when no course or more than one fits.
    A course fits when all its words are in the entry (or all words of the entry in the course name), or most on both sides."""
    e = woerter(kurs_text)
    if not e:
        return None, "kein Kursname"
    rang = []
    for cid, name in kurse.items():
        c = woerter(name)
        hit = len(set(c) & set(e))
        if not c or not hit:
            continue
        dc, de = hit / len(set(c)), hit / len(set(e))
        if dc == 1 or de == 1 or (dc >= 0.6 and de >= 0.6):
            rang.append((max(dc, de), min(dc, de), hit, cid))
    if not rang:
        return None, "passt zu keinem Kurs"
    rang.sort(reverse=True)
    if len(rang) > 1 and rang[0][:3] == rang[1][:3]:
        return None, "passt zu mehreren Kursen"
    cid = rang[0][3]
    rest = [w for w in e if w not in set(woerter(kurse[cid]))]
    return int(cid), " ".join(rest)


def _schluessel(s: str | None) -> str:
    return "".join(re.findall(r"[a-z0-9]+", (s or "").lower()))


def eigener_jahrgang(settings: dict, kursnamen: list[str]) -> list[str]:
    """Codes the user's year group may be written as: from the settings (programme + year) and from the Canvas course names
    ("XY3_Semester1_…"). Compared without case, blanks and dashes."""
    l2 = (settings or {}).get("layer2") or {}
    out = []
    if l2.get("programme") and l2.get("year"):
        out.append(_schluessel(f"{l2['programme']}{l2['year']}"))
    vorn = Counter(_schluessel(n.split("_")[0]) for n in kursnamen if "_" in (n or ""))
    if vorn:
        code, n = vorn.most_common(1)[0]
        if code and n >= max(2, len(kursnamen) // 2) and re.search(r"\d", code):
            out.append(code)
    return list(dict.fromkeys(out))


def lesen(store: Store, settings: dict | None = None, today: date | None = None) -> dict | None:
    """The schedule that is valid now, matched to the user's courses. None when the school folder holds no schedule
    with a date from today on. Result: {jahrgang, quellen, stand, eintraege: [...], offen: [text, ...]}."""
    today = today or date.today()
    settings = settings if settings is not None else (read_json(store.system("settings.json"), {}) or {})
    st = store.state()
    kurse = {int(cid): c["name"] for cid, c in (st.get("courses") or {}).items() if not c.get("info")}
    roh = []
    for cid in kurse:
        roh.append(str((read_json(store.raw(str(cid), "course.json"), {}) or {}).get("name") or ""))
    codes = eigener_jahrgang(settings, roh)
    uni = (settings.get("layer2") or {}).get("university")
    dirs = [store.uni_dir(uni)] if uni else sorted(p for p in (store.root / "2_hochschule").glob("*") if p.is_dir())
    plaene = []
    for ud in dirs:
        for f in kandidaten(ud):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            ein = lies_text(text, f.name)
            if len(ein) < 2 or not any(e["datum"] >= today.isoformat() for e in ein):
                continue                                      # not a schedule, or one of an earlier exam period
            meta, _ = _kopf(text)
            titel = _schluessel(re.sub(r"\.[A-Za-z0-9]{2,5}$", "", meta.get("datei") or re.sub(r"_\d+\.md$|\.md$", "", f.name[11:])))
            plaene.append({"datei": f, "titel": titel, "geaendert": meta.get("geaendert") or f.name[:10], "eintraege": ein})
    if not plaene:
        return None
    plaene.sort(key=lambda p: (p["geaendert"], p["datei"].name), reverse=True)
    offen, gewaehlt, gesehen = [], [], set()
    for p in plaene:                                          # the same schedule as Word and PDF: the newest wins
        if p["titel"] in gesehen:
            neu = next(x for x in gewaehlt if x["titel"] == p["titel"])
            sig = lambda x: sorted((_schluessel(e["jahrgang"]), e["datum"], e["zeit"] or "", e["bis"] or "", _schluessel(e["text"])) for e in x["eintraege"])  # noqa: E731
            if sig(neu) != sig(p):
                offen.append(f"Zwei Fassungen des Prüfungsplans unterscheiden sich: „{neu['datei'].name}“ (neuer, gilt) und „{p['datei'].name}“")
            continue
        gesehen.add(p["titel"])
        gewaehlt.append(p)

    eintraege, jahrgang = [], None
    for p in gewaehlt:
        teile = {}
        for e in p["eintraege"]:
            teile.setdefault(e["jahrgang"], []).append(e)
        namen = [j for j in teile if j]
        eigene = [j for j in namen if _schluessel(j) in codes]
        if namen and not eigene:
            # no section carries the user's code: the one section in which the user's courses stand (and no other)
            treffer = {j: sum(1 for e in teile[j] if zuordnen(e["text"].split("(")[0], kurse)[0]) for j in namen}
            gut = [j for j, n in treffer.items() if n >= 2]
            eigene = gut if len(gut) == 1 else []
            if not eigene:
                offen.append(f"Prüfungsplan „{p['datei'].name}“: Jahrgang nicht erkannt (Abschnitte: {', '.join(namen)})")
                continue
        jahrgang = jahrgang or (eigene[0] if eigene else None)
        for j in (eigene or [None]):
            for e in teile.get(j, []):
                art = art_von(e["text"])
                m = re.match(r"^(.*?)\s*\(([^()]*)\)\s*$", e["text"])
                kurs_text, zusatz = (m.group(1), m.group(2)) if m else (e["text"], "")
                row = {"datum": e["datum"], "zeit": e["zeit"], "bis": e["bis"], "text": e["text"], "art": art, "zusatz": zusatz,
                       "nachpruefung": bool(NACH.search(e["text"])), "jahrgang": j, "quelle": store.rel(p["datei"]),
                       "course_id": None, "kurs": None, "detail": ""}
                if art != "kein_termin":
                    cid, rest = zuordnen(kurs_text, kurse)
                    if cid is None:
                        offen.append(f"Prüfungsplan: „{e['text']}“ am {date.fromisoformat(e['datum']):%d.%m.%Y}"
                                     f"{' ' + e['zeit'] if e['zeit'] else ''} – {rest}, bitte zuordnen")
                    else:
                        row.update({"course_id": cid, "kurs": kurse[cid], "detail": rest})
                eintraege.append(row)
    if not eintraege and not offen:
        return None
    eintraege.sort(key=lambda e: (e["datum"], e["zeit"] or ""))
    return {"schicht": 2, "art": "gemessen (aus der Datei gelesen, ohne KI)", "jahrgang": jahrgang,
            "quellen": [store.rel(p["datei"]) for p in gewaehlt], "stand": max(str(p["geaendert"])[:10] for p in gewaehlt),
            "eintraege": eintraege, "offen": offen}


def schreiben(store: Store, plan: dict | None) -> None:
    """2_hochschule/<Uni>/pruefungsplan.json – written only when the content changed (a cloud folder dislikes
    files that are saved again and again)."""
    if not plan or not plan.get("quellen"):
        return
    teile = Path(plan["quellen"][0].replace("\\", "/")).parts
    if len(teile) < 2:
        return
    path = store.root / teile[0] / teile[1] / DATEI            # 2_hochschule/<Uni>/pruefungsplan.json
    if read_json(path, None) != plan:
        write_json(path, plan)


# --------------------------------------------------------------------------- Canvas calendar

def kalender_termine(events: list) -> list[dict]:
    """Entries of a course calendar that are not a normal class: a title used once or twice that names an exam, a
    presentation or a hand-in ("… - Final Exam"). Times in local time: [{datum, zeit, bis, titel, art}]."""
    from .crawl import local
    evs = [e for e in (events if isinstance(events, list) else []) if e.get("start_at")]
    n = Counter((e.get("title") or "").strip() for e in evs)
    out = []
    for e in evs:
        titel = (e.get("title") or "").strip()
        if n[titel] > 2 or re.search(r"(?i)\(ta session\)|cancel", titel):
            continue
        art = art_von(f"{titel} {e.get('location_name') or ''}")
        if art in ("unbekannt", "kein_termin"):
            continue
        s, en = local(e["start_at"]), local(e.get("end_at"))
        out.append({"datum": s.date().isoformat(), "zeit": s.strftime("%H:%M"),
                    "bis": en.strftime("%H:%M") if en and en > s else None, "titel": titel, "art": art})
    return out


def zeit_text(p: dict) -> str | None:
    return f"{p['zeit']}–{p['bis']}" if p.get("zeit") and p.get("bis") else p.get("zeit")


def _uhr(s: str | None) -> str | None:
    """First clock time in a text, as HH:MM."""
    m = re.search(r"(?<!\d)(\d{1,2})[:.](\d{2})(?!\d)", s or "")
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else None


def _tm(iso: str) -> str:
    return f"{date.fromisoformat(iso):%d.%m.}"


def abgleich(cex: list, plan: list, kal: list, today: date, name: str) -> dict:
    """Bring the three sources of one course together. cex = exams from the syllabus (changed in place), plan = schedule
    entries of this course, kal = special entries of the Canvas calendar (kalender_termine).
    Order: schedule > Canvas calendar > syllabus. Returns {"termine": [...], "abgaben": [...], "hinweise": [(de, en, datum)]}:
    dates that are not an exam (presentations, hand-ins) and the differences between the sources, in plain words."""
    iso = today.isoformat()
    plan = [p for p in plan if p["datum"] >= iso and p["art"] != "kein_termin"]
    kal = [k for k in kal if k["datum"] >= iso]
    frei = [ex for ex in cex if not ex.get("entfaellt") and not ex.get("geschrieben")
            and not (ex.get("datum") and ex["datum"] < iso)]
    termine, abgaben, hinweise, benutzt = [], [], [], []

    def waehle(praes: bool):
        rest = [ex for ex in frei if not any(ex is b for b in benutzt)]
        ist_p = lambda ex: bool(PRAES.search(f"{ex.get('art', '')} {ex.get('format', '')}"))  # noqa: E731
        rest = [ex for ex in rest if ist_p(ex) == praes and not pruefung.is_midterm(ex.get("art"))]
        rest.sort(key=lambda ex: 0 if pruefung.kind(ex.get("art"))[0] == "final" else 1)
        return rest[0] if rest else None

    def setze(ex, p, quelle, q_de, q_en):
        alt_d, alt_z = ex.get("datum") if not ex.get("ungefaehr") else None, _uhr(ex.get("zeit"))
        if alt_d and alt_d != p["datum"]:
            wann = f"{_tm(p['datum'])}{' ' + p['zeit'] if p.get('zeit') else ''}"
            hinweise.append((f"{name} – {ex['art']}: laut {q_de} am {wann}, laut Syllabus am {_tm(alt_d)} – "
                             f"gezeigt wird der {_tm(p['datum'])} ({q_de}).",
                             f"{name} – {ex['art']}: {wann} according to the {q_en}, {_tm(alt_d)} according to the syllabus – "
                             f"shown: {_tm(p['datum'])} ({q_en}).", p["datum"]))
        ex.update({"datum": p["datum"], "quelle": quelle})
        if quelle == "pruefungsplan":                        # kept for analyze: the entry survives a ✕ on this exam
            ex["_plan"] = {"datum": p["datum"], "zeit": zeit_text(p), "art": p["art"], "text": p["text"],
                           "detail": p.get("detail") or "", "quelle": "pruefungsplan"}
        if p.get("zeit"):
            ex["zeit"] = zeit_text(p)
        for k in ("ungefaehr", "zeitraum", "verteilt"):
            ex.pop(k, None)
        benutzt.append(ex)
        return ex

    kal_frei = list(kal)
    for p in plan:
        same = next((k for k in kal_frei if k["datum"] == p["datum"]), None) or \
            next((k for k in kal_frei if k["art"] == p["art"]), None)
        if same:
            kal_frei.remove(same)
        if p.get("nachpruefung"):
            ex = None
        elif p["art"] == "pruefung":
            ex = waehle(False) or {"art": "Final", "datum": None, "zeit": None, "format": p["text"], "stoff": None}
            if not any(ex is x for x in cex):
                cex.append(ex)
            setze(ex, p, "pruefungsplan", "Prüfungsplan", "exam schedule")
        elif p["art"] == "praesentation":
            ex = waehle(True)
            if ex:
                setze(ex, p, "pruefungsplan", "Prüfungsplan", "exam schedule")
        else:
            ex = None
        if same:                                             # schedule and Canvas calendar: same day, same start?
            if same["datum"] != p["datum"] or (p.get("zeit") and same["zeit"] != p["zeit"]):
                wann = f"{_tm(p['datum'])} {p.get('zeit') or ''}".rstrip()
                hinweise.append((f"{name} – „{p['text']}“: laut Prüfungsplan am {wann}, laut Canvas-Kalender am {_tm(same['datum'])} "
                                 f"{same['zeit']} – gezeigt wird der Prüfungsplan, bitte klären.",
                                 f"{name} – “{p['text']}”: {wann} according to the exam schedule, {_tm(same['datum'])} {same['zeit']} "
                                 f"according to the Canvas calendar – the schedule is shown, please check.", p["datum"]))
            elif ex is not None and p.get("zeit") and not p.get("bis") and same.get("bis"):
                ex["zeit"] = f"{p['zeit']}–{same['bis']}"    # same start in both: the calendar adds the end
        if ex is None:
            row = {"datum": p["datum"], "zeit": zeit_text(p), "art": p["art"], "text": p["text"], "detail": p.get("detail") or "",
                   "quelle": "pruefungsplan", **({"nachpruefung": True} if p.get("nachpruefung") else {})}
            (abgaben if p["art"] == "abgabe" else termine).append(row)
    if plan:
        # the course is in the schedule: a syllabus exam the schedule does not list is not shown as a sure exam
        for ex in frei:
            if not any(ex is b for b in benutzt) and not pruefung.is_midterm(ex.get("art")):
                ex["nicht_im_plan"] = True
                for k in ("ungefaehr", "zeitraum", "verteilt"):
                    ex.pop(k, None)
    else:
        for k in kal_frei:                                   # no schedule for this course: Canvas calendar > syllabus
            p = {**k, "text": k["titel"]}
            ex = waehle(k["art"] == "praesentation") if k["art"] in ("pruefung", "praesentation") else None
            if ex is None and k["art"] == "pruefung" and pruefung.kind(k["titel"])[0] in ("final", "exam"):
                ex = {"art": "Final" if pruefung.kind(k["titel"])[0] == "final" else "Exam", "datum": None, "zeit": None,
                      "format": k["titel"], "stoff": None}
                cex.append(ex)
            if ex is not None:
                setze(ex, p, "canvas_kalender", "Canvas-Kalender", "Canvas calendar")
            else:
                (abgaben if k["art"] == "abgabe" else termine).append(
                    {"datum": k["datum"], "zeit": zeit_text(k), "art": k["art"], "text": k["titel"], "detail": "", "quelle": "canvas_kalender"})
    return {"termine": termine, "abgaben": abgaben, "hinweise": hinweise}


def aufgabe_zu(abgabe: dict, groups: list, kursname: str) -> dict | None:
    """The Canvas assignment a hand-in of the schedule means ("… – Self Reflection (online submission)"): the one
    assignment (or assignment group) of the course whose name carries the words left over after the course name."""
    want = set(woerter(abgabe.get("detail"))) - set(woerter(kursname))
    if not want:
        return None
    hits = []
    for g in groups if isinstance(groups, list) else []:
        for a in g.get("assignments", []) or []:
            if want <= set(woerter(a.get("name"))) or want <= set(woerter(g.get("name"))):
                hits.append(a)
    return hits[0] if len(hits) == 1 else None


def pruefungstage(sessions_days: list[date], kal: list, plan: list, zeitraeume: list | None) -> set[date]:
    """Days in a course calendar that are an exam, a final presentation or a hand-in date – not a class. They do not
    count as course days (the school entered the January exams into the Canvas calendar, and every course suddenly had
    one class day more: 2 of 13 missed became 2 of 14)."""
    out = {date.fromisoformat(p["datum"]) for p in plan if p["art"] != "kein_termin"}
    perioden = []
    for z in zeitraeume or []:
        if z.get("art") in ("pruefungen", "nachpruefungen"):
            try:
                perioden.append((date.fromisoformat(z["von"]), date.fromisoformat(z["bis"])))
            except (KeyError, ValueError):
                pass
    for k in kal:
        d = date.fromisoformat(k["datum"])
        if any(a <= d <= b for a, b in perioden) or k["art"] == "abgabe" \
                or pruefung.kind(k["titel"])[0] == "final":
            out.add(d)
    return out & set(sessions_days)


def zeit_aus_kalender(ex: dict, sessions: list, today: date, name: str):
    """An upcoming exam on a class day (a mid-term): the Canvas calendar knows when that class is. No time from the
    syllabus -> the time of the class. A syllabus time outside the class -> the calendar is shown and the difference
    returned as (de, en, datum). Two classes on that day: nothing is assumed."""
    if not ex.get("datum") or ex.get("quelle") or ex.get("ungefaehr") or ex.get("geschrieben") or ex["datum"] < today.isoformat():
        return None
    tag = [s for s in sessions if s["start"][:10] == ex["datum"] and not s.get("optional")]
    if len(tag) != 1:
        return None
    von, bis = tag[0]["start"][11:16], (tag[0].get("end") or "")[11:16]
    kal = f"{von}–{bis}" if bis and bis > von else von
    alt = _uhr(ex.get("zeit"))
    if alt is None:
        ex.update({"zeit": kal, "zeit_quelle": "canvas_kalender"})
        return None
    if von <= alt <= (bis or von):
        return None
    alt_text = ex["zeit"]
    ex.update({"zeit": kal, "zeit_quelle": "canvas_kalender"})
    return (f"{name} – {ex.get('art')} am {_tm(ex['datum'])}: laut Canvas-Kalender {kal}, laut Syllabus {alt_text} – "
            f"gezeigt wird der Canvas-Kalender, bitte klären.",
            f"{name} – {ex.get('art')} on {_tm(ex['datum'])}: {kal} according to the Canvas calendar, {alt_text} according to the "
            f"syllabus – the calendar is shown, please check.", ex["datum"])
