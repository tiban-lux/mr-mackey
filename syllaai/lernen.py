"""Etappe 8 – Lernfunktionen (architecture 10_Funktionen_Lernprofil).

Lernstoff (AI-generated from the course files, one file per course):
    3_kurse/<Kurs>/lernen/lernstoff.json   – summaries + cards, course language + user's language
Progress (Schicht 4, "gemessen"):
    4_student/lernfortschritt.json         – one record per card (Leitner box, due date, right/wrong)
    4_student/lernprofil.md                – human-readable: per chapter known / weak / not assessable
Plan:
    3_kurse/<Kurs>/lernen/lernplan.json + .ics – weekly goals up to the exam

Repetition: 5 boxes. Right -> next box, wrong -> box 1 (due again today).
Rule 6 / Abwesenheit-Prinzip: fewer than MIN_ANSWERS answers in a chapter = "nicht beurteilbar", never "weak".
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

from .storage import Store, read_json, write_json, write_md

INTERVAL_DAYS = {1: 1, 2: 2, 3: 4, 4: 8, 5: 16}
MIN_ANSWERS = 3
WEAK_BELOW = 0.6
PREP_TASK, PREP_EXAM = 5, 10   # same estimate as the load curve in the dashboard


def card_id(course_id: int, chapter_id: str, idx: int) -> str:
    return f"{course_id}:{chapter_id}-{idx}"


def load_all(store: Store) -> dict:
    """{course_id: lernstoff} for every course that has a lernstoff.json; adds card ids."""
    out = {}
    for f in sorted((store.root / "3_kurse").glob("*/lernen/lernstoff.json")):
        ls = read_json(f)
        if not ls or "kapitel" not in ls:
            continue
        cid = int(ls["course_id"])
        for ch in ls["kapitel"]:
            for i, k in enumerate(ch.get("karten", [])):
                k["id"] = card_id(cid, ch["id"], i)
        ls["ordner"] = f.parent.parent.name
        out[cid] = ls
    return out


def progress(store: Store) -> dict:
    p = read_json(store.student("lernfortschritt.json"), None) or {}
    p.setdefault("karten", {})
    p.setdefault("verlauf", [])
    return p


def answer(store: Store, cid: str, ok: bool, today: date | None = None) -> dict:
    """Record one answer (Leitner) and refresh the readable profile."""
    today = today or date.today()
    p = progress(store)
    r = p["karten"].get(cid) or {"box": 0, "richtig": 0, "falsch": 0}
    if ok:
        r["box"] = min(5, max(1, r["box"]) + 1) if r["box"] else 2
        r["richtig"] += 1
    else:
        r["box"] = 1
        r["falsch"] += 1
    r["faellig"] = (today + timedelta(days=INTERVAL_DAYS[r["box"]] if ok else 0)).isoformat()
    r["zuletzt"] = datetime.now().isoformat(timespec="seconds")
    p["karten"][cid] = r
    p["verlauf"].append({"zeit": r["zuletzt"], "karte": cid, "ok": bool(ok)})
    p["verlauf"] = p["verlauf"][-5000:]
    write_json(store.student("lernfortschritt.json"), p)
    write_profile(store, p)
    return r


def chapter_stats(ch: dict, p: dict, today: date | None = None) -> dict:
    today = (today or date.today()).isoformat()
    ids = [k["id"] for k in ch.get("karten", [])]
    recs = [p["karten"].get(i) for i in ids]
    right = sum(r["richtig"] for r in recs if r)
    wrong = sum(r["falsch"] for r in recs if r)
    n = right + wrong
    due = sum(1 for r in recs if not r or r.get("faellig", today) <= today)
    sure = sum(1 for r in recs if r and r["box"] >= 4)
    quote = right / n if n else None
    state = "nicht beurteilbar" if n < MIN_ANSWERS else ("schwach" if quote < WEAK_BELOW else ("sicher" if sure == len(ids) else "in Arbeit"))
    return {"karten": len(ids), "gesehen": sum(1 for r in recs if r), "faellig": due, "sicher": sure,
            "antworten": n, "quote": quote, "stand": state}


def write_profile(store: Store, p: dict | None = None) -> Path:
    """4_student/lernprofil.md – Block 'gemessen' + 'abgeleitet' (architecture: Lernprofil Schicht 4)."""
    p = p or progress(store)
    L = ["# Lernprofil – gemessen", "",
         f"Grundlage: Antworten im Lernmodus. Unter {MIN_ANSWERS} Antworten pro Kapitel = nicht beurteilbar.", ""]
    for cid, ls in load_all(store).items():
        L += [f"## {ls['kurs']}", "", "| Kapitel | Karten | gesehen | sicher | Quote | Stand |", "|---|---|---|---|---|---|"]
        weak = []
        for ch in ls["kapitel"]:
            s = chapter_stats(ch, p)
            q = "–" if s["quote"] is None else f"{round(s['quote'] * 100)} %"
            L.append(f"| {ch['kapitel']} {ch['titel'][0]} | {s['karten']} | {s['gesehen']} | {s['sicher']} | {q} | {s['stand']} |")
            if s["stand"] == "schwach":
                weak.append(f"Kapitel {ch['kapitel']} ({ch['titel'][0]})")
        L += ["", "**Schwachstellen (abgeleitet):** " + (", ".join(weak) if weak else "keine erkennbar (oder noch nicht beurteilbar)"), ""]
    return write_md(store.student("lernprofil.md"), {"schicht": 4, "block": "Lernprofil", "art": "gemessen + abgeleitet",
                                                    "stand": date.today().isoformat()}, "\n".join(L))


def write_summaries(store: Store) -> list[Path]:
    """Readable copy of the summaries per course: 3_kurse/<Kurs>/lernen/kurzfassungen.md (both languages)."""
    out = []
    for cid, ls in load_all(store).items():
        L = [f"# {ls['kurs']} – Kurzfassungen", "", f"_{ls.get('erstellt_von', '')} · Stand {ls.get('erstellt', '')}_", ""]
        for ch in ls["kapitel"]:
            L += [f"## Kapitel {ch['kapitel']}: {ch['titel'][0]}", f"_{ch['titel'][1]} · Sitzung {ch['sitzung']} · {ch['datum']} · Quelle: dateien/{ch['datei']}_", ""]
            L += [f"- {k[0]}\n  - _{k[1]}_" for k in ch["kurz"]] + [""]
        path = store.root / "3_kurse" / ls["ordner"] / "lernen" / "kurzfassungen.md"
        out.append(write_md(path, {"schicht": 3, "course_id": cid, "art": "Kurzfassung (KI)", "stand": ls.get("erstellt")}, "\n".join(L)))
    return out


# ---------- Lernplan (architecture 10: "Stoff bis Prüfung -> Kalender") ----------

def _daily_load(lage: dict, days: list[date], skip_exam_course: int | None, done: dict) -> dict:
    """Estimated preparation load per day (deadlines 5 days, exams 10 days ahead). Ignores ✓/✕ items."""
    load = {d: 0.0 for d in days}
    items = [(date.fromisoformat(t["due"][:10]), 2 if (t.get("group_weight") or 0) >= 15 else 1, PREP_TASK)
             for t in lage.get("tasks", []) if t.get("due") and not t.get("missing") and not done.get(f"task:{t['id']}")
             and not t.get("exam_key")]                 # the hand-in of an exam day is counted with the exam
    items += [(date.fromisoformat(e.get("verteilt") or e["datum"]), 3, PREP_EXAM) for e in lage.get("exams", [])
              if e.get("datum") and e.get("course_id") != skip_exam_course]
    for due, w, P in items:
        for k in range(P):
            d = due - timedelta(days=k)
            if d in load:
                load[d] += w * (1 - k / P)
    return load


def _ics_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_weeks(weeks: list[dict], kurs: str, cid: int) -> str:
    L = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//SyllaAI//Lernplan//DE", "CALSCALE:GREGORIAN",
         f"X-WR-CALNAME:Mr. Mackey Lernplan {kurs}"]
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    for e in weeks:
        d = date.fromisoformat(e["woche"])
        L += ["BEGIN:VEVENT", f"UID:syllaai-{cid}-w{d:%Y%m%d}@syllaai", f"DTSTAMP:{stamp}",
              f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=7):%Y%m%d}",
              f"SUMMARY:{_ics_escape('Mr. Mackey · ' + e['titel'])}", f"DESCRIPTION:{_ics_escape(e['text'])}",
              "TRANSP:TRANSPARENT", "END:VEVENT"]
    L.append("END:VCALENDAR")
    return "\r\n".join(L) + "\r\n"


def plan(store: Store, today: date | None = None) -> list[Path]:
    """Weekly plan per course with learning material and a future exam (no fixed days/minutes –
    how much time there is differs every day; closer to the exam = more).
    - weeks from this week to the exam week; the last week before the exam = repetition (weakest first) + mock exam
    - chapters spread with rising intensity (weight 1 -> 2), weeks with a high load get less
    - stable while chapters + exam date stay the same (✓ per week stays valid)"""
    today = today or date.today()
    lage = read_json(store.system("lage.json"), {}) or {}
    done = read_json(store.student("erledigt.json"), {}) or {}
    prog = progress(store)
    out = []
    for cid, ls in load_all(store).items():
        exams = sorted((e for e in lage.get("exams", []) if e.get("course_id") == cid and e.get("datum")
                        and date.fromisoformat(e["datum"]) > today), key=lambda e: e["datum"])
        if not exams:
            continue
        exam = exams[0]
        ex_day = date.fromisoformat(exam["datum"])
        chap_ids = [c["id"] for c in ls["kapitel"]]
        base = store.root / "3_kurse" / ls["ordner"] / "lernen"
        old = read_json(base / "lernplan.json", {}) or {}
        if old.get("pruefung") == exam["datum"] and old.get("kapitel") == chap_ids and old.get("version") == 2:
            out.append(base / "lernplan.json")
            continue
        monday = today - timedelta(days=today.weekday())
        if today.weekday() >= 5:       # Sat/Sun: this week is basically over -> start next Monday
            monday += timedelta(days=7)
        weeks = []
        w = monday
        while w < ex_day:              # every week that starts before the exam day
            weeks.append(w)
            w += timedelta(days=7)
        learn_w, rev_w = (weeks[:-1], weeks[-1]) if len(weeks) >= 2 else (weeks, weeks[-1])
        days = [today + timedelta(days=k) for k in range((ex_day - today).days)]
        dload = _daily_load(lage, days, cid, done)
        wload = {wk: sum(v for d, v in dload.items() if wk <= d < wk + timedelta(days=7)) for wk in learn_w}
        mx = max(wload.values()) if wload else 0
        n = len(learn_w)
        wt = [(1 + (k / (n - 1) if n > 1 else 0)) * (1 - 0.5 * (wload[wk] / mx if mx else 0)) for k, wk in enumerate(learn_w)]
        N = len(chap_ids)
        raw = [N * x / sum(wt) for x in wt]       # largest-remainder split of the chapters over the weeks
        cnt = [int(r) for r in raw]
        for k in sorted(range(n), key=lambda k: raw[k] - cnt[k], reverse=True)[:N - sum(cnt)]:
            cnt[k] += 1
        by_id = {c["id"]: c for c in ls["kapitel"]}
        weeks_out, pos = [], 0
        for k, wk in enumerate(learn_w):
            weeks_out.append({"woche": wk.isoformat(), "art": "lernen", "kapitel": chap_ids[pos:pos + cnt[k]]})
            pos += cnt[k]

        def weakness(c):
            st = chapter_stats(c, prog, today)
            return (0 if st["stand"] == "schwach" else 1 if st["stand"] == "nicht beurteilbar" else 2, st["quote"] or 0)

        weeks_out.append({"woche": rev_w.isoformat(), "art": "wiederholen",
                          "kapitel": [c["id"] for c in sorted(ls["kapitel"], key=weakness)],
                          "probe": (ex_day - timedelta(days=1)).isoformat()})
        short = "".join(x[0] for x in ls["kurs"].split()[:3]).upper()
        for e in weeks_out:
            names = [f"Kap. {by_id[i]['kapitel']} {by_id[i]['titel'][0]}" for i in e["kapitel"]]
            if e["art"] == "lernen":
                e["titel"] = f"{short} diese Woche: " + (", ".join(f"Kap. {by_id[i]['kapitel']}" for i in e["kapitel"]) or "aufholen")
                e["text"] = ("Kurzfassung lesen + Karten üben, Zeit frei einteilen: " + "; ".join(names)) if names \
                    else "Keine neuen Kapitel – volle Woche, aufholen oder wiederholen"
            else:
                e["titel"] = f"{short} Wiederholung + Probeprüfung"
                e["text"] = (f"Schwächste Kapitel zuerst, alle Karten. Probeprüfung am {date.fromisoformat(e['probe']):%d.%m.}. "
                             f"{exam.get('art')} am {ex_day:%d.%m.%Y}" + (" (ca., Prüfungswochen)" if exam.get("ungefaehr") else ""))
        data = {"version": 2, "course_id": cid, "kurs": ls["kurs"], "pruefung": exam["datum"], "pruefung_art": exam.get("art"),
                "ungefaehr": bool(exam.get("ungefaehr")), "kapitel": chap_ids, "erstellt": today.isoformat(),
                "regel": "Wochenziele statt Tage: Zeit frei einteilen · je näher die Prüfung, desto mehr · "
                         "volle Wochen bekommen weniger · letzte Woche Wiederholung, schwächste zuerst",
                "wochen": weeks_out}
        write_json(base / "lernplan.json", data)
        (base / "lernplan.ics").write_text(_ics_weeks(weeks_out, ls["kurs"], cid), encoding="utf-8", newline="")
        out.append(base / "lernplan.json")
    return out
