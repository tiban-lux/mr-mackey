"""Etappe 3b – Müllfilter (architecture 05_Erkundungsweg).

Every announcement goes into exactly one bin: kalender (pflicht/optional) · wichtig · muell.
⭐ Erasmus-relevant -> always wichtig + pflicht. Reminders are compared with the original
and only kept when they add something new. Per-student moves (layer 4), e.g. CEO talks -> wichtig.
Announcements of the teaching courses are always 'wichtig' (they come from the lecturer).
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from .storage import Store, read_json, write_json, write_md

ERASMUS = re.compile(r"(?i)erasmus|taken into (account|consideration)")
MANDATORY = re.compile(r"(?i)\bmandatory\b|compulsory|obligatory")
REMINDER = re.compile(r"(?i)\breminder\b|^\W*tomorrow\b|^\W*today\b|\bdeadline extended\b|^\W*confirmed\b|\bupdate\b|final day")
WICHTIG = re.compile(r"(?i)exam|grade|deadline|schedule|handbook|policy|attendance|enrol|retake|make-?up|access card|payment|"
                     r"banking|phishing|insurance|peer review|professor survey|campus closure|change of|important|action required|"
                     r"social impact|accounting system|information for semester|student id|diploma|calendar|visible|enrolment|classes")
EVENT = re.compile(r"(?i)ceo talk|career fair|fintech|visit|ceremony|town ?hall|party|social event|game night|board game|"
                   r"conference|lecture|session|networking|lunch|event|ice skating|billiards|bowling|laser tag|food fair|tedx|concert|invitation")
STRONG_MUELL = re.compile(r"(?i)what'?s your count|interest check|rotunda|hult prize|creative shock|eureka|feedback form|winner")
MUELL = re.compile(r"(?i)interest check|survey|summer school|study trip|trip\b|competition|challenge|contest|opportunit|"
                   r"club|job|bootcamp|program(me)?\b|rotunda|welcome [a-z]+!|winner|count\b|hackathon|prize|lunchtime|"
                   r"printing|marathon|duck race|whatsapp community|project from your fellow|decorum|rooms reorgani")
CEO = re.compile(r"(?i)ceo talk")

STOP = set("the a an and or of for to at in on with your our is are be lsb bib event reminder final tomorrow today".split())


def _tokens(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP and len(w) > 2}


def classify(title: str, text: str, info_course: bool, moves: dict) -> dict:
    full = f"{title}\n{text}"
    r = {"fach": None, "pflicht": False, "erasmus": False, "erinnerung": bool(REMINDER.search(title))}
    if not info_course:
        r["fach"] = "wichtig"
        return r
    if ERASMUS.search(full):
        r.update(fach="wichtig", pflicht=True, erasmus=True)
        return r
    if moves.get("ceo_talk") and CEO.search(title):
        r.update(fach=moves["ceo_talk"])
        return r
    if MANDATORY.search(full):
        r["pflicht"] = True
    if STRONG_MUELL.search(title) and not r["pflicht"]:
        r["fach"] = "muell"
    elif WICHTIG.search(title):
        r["fach"] = "wichtig"
    elif MUELL.search(title) and not r["pflicht"]:
        r["fach"] = "muell"
    elif EVENT.search(title) or r["pflicht"]:
        r["fach"] = "kalender"
    else:
        r["fach"] = "muell"
    return r


def run(store: Store, academic_start: str | None = None, log=print) -> dict:
    from .storage import academic_year
    academic_start = academic_start or academic_year()[0]
    settings = read_json(store.system("settings.json"), {}) or {}
    moves = settings.get("filter_moves") or {}
    st = store.state()
    out, counts = [], {}
    for cid, c in (st.get("courses") or {}).items():
        anns = read_json(store.raw(cid, "announcements.json"), []) or []
        if not isinstance(anns, list):
            continue
        anns = sorted(anns, key=lambda a: a.get("posted_at") or a.get("created_at") or "")
        prior: list[dict] = []
        for a in anns:
            from .crawl import strip_html
            text = strip_html(a.get("message"))
            res = classify(a.get("title", ""), text, c.get("info"), moves)
            posted = (a.get("posted_at") or a.get("created_at") or "")[:10]
            res["aktuell"] = posted >= academic_start
            # reminder -> compare with original
            if res["erinnerung"]:
                tk = _tokens(a.get("title", ""))
                orig = max(prior, key=lambda p: len(tk & p["tk"]), default=None)
                if orig and len(tk & orig["tk"]) >= 2:
                    res["original"] = orig["id"]
                    new = (ERASMUS.search(text) and not ERASMUS.search(orig["text"])) or \
                          re.search(r"(?i)extended|changed|new date|moved|postponed|cancel|exceptionally", text)
                    res["neues"] = bool(new)
                    if not new:
                        res["fach"] = "duplikat"
            prior.append({"id": a["id"], "tk": _tokens(a.get("title", "")), "text": text})
            res.update({"id": a["id"], "kurs_id": int(cid), "kurs": c["name"], "titel": a.get("title"), "datum": posted,
                        "link": a.get("html_url")})
            out.append(res)
            key = f"{'aktuell' if res['aktuell'] else 'alt'}:{res['fach']}"
            counts[key] = counts.get(key, 0) + 1
    write_json(store.system("announcements.json"), out)

    # readable overview for layer 2 (current year, not trash)
    info = [o for o in out if o["aktuell"] and o["fach"] in ("wichtig", "kalender") and
            (st.get("courses", {}).get(str(o["kurs_id"])) or {}).get("info")]
    if info:
        uni_dir = store.resolve(next(c["dir"] for c in st["courses"].values() if c.get("info"))).parent
        rows = ["| Datum | Fach | Titel |", "|---|---|---|"]
        for o in sorted(info, key=lambda o: o["datum"], reverse=True):
            tag = ("⭐ " if o["erasmus"] else "") + ("Pflicht · " if o["pflicht"] else "") + o["fach"]
            rows.append(f"| {o['datum']} | {tag} | [{o['titel']}]({o['link']}) |")
        write_md(uni_dir / "student_guide" / "uebersicht.md",
                 {"schicht": 2, "stand": datetime.now().date().isoformat(), "quelle": "Müllfilter"},
                 "# Student Guide – Wichtig & Kalender (aktuelles Studienjahr)\n\n" + "\n".join(rows))
    log(f"  Müllfilter: {counts}")
    return {"counts": counts, "items": len(out)}
