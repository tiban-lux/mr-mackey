"""Etappe 4 + 5 – profiles (layers 2–4) and derived figures (architecture 06/04/07/08).

Inputs: raw Canvas data (crawl), announcement bins (filter), AI-step files in _system/
(kursregeln.json = rules read from syllabi, handlungen.json = concrete actions),
measured attendance (_system/anwesenheit.json, Roll Call via browser).
Output: _system/lage.json (single source for dashboard + briefings) and readable Markdown.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .crawl import local
from .storage import Store, read_json, write_json, write_md

TZ = ZoneInfo("Europe/Luxembourg")
SUB_LABEL = {"online_text_entry": "Text", "online_upload": "Datei", "online_quiz": "Quiz", "external_tool": "Tool",
             "none": "in der Sitzung", "not_graded": "–", "on_paper": "Papier"}


def cancelled(ex: dict) -> bool:
    """The syllabus says this exam does NOT take place ("kein Final", "no final exam", "entfällt")."""
    import re
    s = f"{ex.get('art', '')} {ex.get('format', '')}"
    return bool(ex.get("entfaellt")) or bool(re.search(
        r"\bkein(e|en)?\s+(final|prüfung|klausur|exam)|\bno\s+(final|exam)|entf(ä|ae)llt|\bcancel{1,2}ed\b", s, re.I))


def _is_optional(ev: dict) -> bool:
    return ev.get("title", "").strip().lower().startswith("(ta session)")


def course_days(events: list) -> tuple[list[date], list[dict]]:
    days, sessions = set(), []
    for e in events if isinstance(events, list) else []:
        s, en = local(e.get("start_at")), local(e.get("end_at"))
        if not s:
            continue
        opt = _is_optional(e)
        if not opt:
            days.add(s.date())
        sessions.append({"start": s.isoformat(), "end": en.isoformat() if en else None, "room": e.get("location_name"),
                         "optional": opt, "note": (e.get("description") or "").replace("<p>", "").replace("</p>", "").strip()})
    return sorted(days), sorted(sessions, key=lambda x: x["start"])


def grade_per_course(groups: list) -> dict:
    num = den = 0.0
    parts = []
    for g in groups if isinstance(groups, list) else []:
        w = g.get("group_weight") or 0
        sc = pp = 0.0
        for a in g.get("assignments", []):
            s = a.get("submission") or {}
            if s.get("score") is None or not s.get("posted_at") or not (a.get("points_possible") or 0) > 0:
                continue
            if "mitigating" in a.get("name", "").lower():
                continue
            sc += s["score"]; pp += a["points_possible"]
            parts.append({"name": a["name"], "score": s["score"], "points": a["points_possible"], "group": g["name"], "weight": w})
        if w > 0 and pp > 0:
            num += w * sc / pp; den += w
    return {"grade20": round(num / den * 20, 1) if den else None, "basis_weight": den, "parts": parts}


def run(store: Store, today: date | None = None, log=print) -> dict:
    today = today or datetime.now(TZ).date()
    now = datetime.now(TZ)
    st = store.state()
    rules = read_json(store.system("kursregeln.json"), {}) or {}
    actions = read_json(store.system("handlungen.json"), {}) or {}
    att = (read_json(store.system("anwesenheit.json"), {}) or {})
    anns = read_json(store.system("announcements.json"), []) or []
    settings = read_json(store.system("settings.json"), {}) or {}
    lang = settings.get("language", "de")
    # Schicht 2: university calendar (holidays, exam weeks) – AI-extracted, optional
    kal = {}
    for f in (store.root / "2_hochschule").glob("*/kalender.json"):
        kal = read_json(f, {}) or {}
        break
    pw = [z for z in kal.get("zeitraeume", []) if z["art"] == "pruefungen" and date.fromisoformat(z["bis"]) >= today]
    exam_weeks = [pw[0]["von"], pw[-1]["bis"]] if pw else None

    courses, tasks, exams, warnings = [], [], [], []
    all_days: list[date] = []
    for cid, c in (st.get("courses") or {}).items():
        if c.get("info"):
            continue
        raw = lambda k: read_json(store.raw(cid, f"{k}.json"), [])  # noqa: E731
        course = raw("course") or {}
        events, groups = raw("events"), raw("assignment_groups")
        days, sessions = course_days(events)
        all_days += days
        r = rules.get(cid, {})
        # attendance (Ableitung 1)
        a = (att.get("kurse") or {}).get(cid, {})
        total = len(days)
        absent = a.get("abwesend")
        pct = round(absent / total * 100, 1) if total and absent is not None else None
        buffer = max(0, math.floor(total * 0.15 + 1e-9) - absent) if pct is not None else None
        status = None if pct is None else ("ueber" if pct > 15 else "grenze" if buffer == 0 else "ok")
        nxt = next((s for s in sessions if not s["optional"] and datetime.fromisoformat(s["start"]) > now), None)
        # grade (Ableitung 2)
        g = grade_per_course(groups)
        # tasks (Ableitung 3) – only where something is to do; concrete action
        for grp in groups if isinstance(groups, list) else []:
            for asg in grp.get("assignments", []):
                sub = asg.get("submission") or {}
                due = local(asg.get("due_at"))
                types = asg.get("submission_types") or []
                if "external_tool" in types and "roll call" in asg.get("name", "").lower():
                    continue
                if "not_graded" in types:
                    continue
                open_ = sub.get("workflow_state") == "unsubmitted" and due and due > now
                missing = bool(sub.get("missing"))
                if not (open_ or missing):
                    continue
                act = (actions.get(str(asg["id"])) or {}).get(lang) or f"{asg['name']} – {', '.join(SUB_LABEL.get(t, t) for t in types)}"
                tasks.append({"course_id": int(cid), "course": c["name"], "id": asg["id"], "title": asg["name"],
                              "action": act, "action_en": (actions.get(str(asg["id"])) or {}).get("en") or act, "due": due.isoformat() if due else None, "missing": missing,
                              "weight_group": grp["name"], "group_weight": grp.get("group_weight") or 0,
                              "link": asg.get("html_url")})
        for ex in r.get("pruefungen", []):
            if cancelled(ex):
                ex["entfaellt"] = True               # shown as a note on the course page, never as an exam
                continue
            if ex.get("datum") and date.fromisoformat(ex["datum"]) >= today:
                exams.append({"course_id": int(cid), "course": c["name"], **ex})
            elif not ex.get("datum") and exam_weeks and "midterm" not in ex.get("art", "").lower() and not cancelled(ex):
                # rule 6: no exact date -> approximate from the university calendar, clearly marked
                ex.update({"datum": exam_weeks[0], "ungefaehr": True, "zeitraum": [exam_weeks[0], exam_weeks[1]]})
                exams.append({"course_id": int(cid), "course": c["name"], **ex})
        courses.append({"id": int(cid), "name": c["name"], "teachers": [t.get("display_name") for t in course.get("teachers") or []],
                        "days_total": total, "days_past": sum(1 for d in days if d <= today), "sessions": sessions,
                        "absent": absent, "rollcall_days": a.get("tage"), "absence_pct": pct, "buffer_days": buffer,
                        "absence_status": status, "absence_rule": r.get("anwesenheit"), "next_class": nxt,
                        "grade20": g["grade20"], "grade_parts": g["parts"], "weights": r.get("gewichte_syllabus"),
                        "canvas_weighted": course.get("apply_assignment_group_weights"),
                        "pass_rules": r.get("bestehensgrenzen"), "exams": r.get("pruefungen", []),
                        "peer_review": r.get("peer_review"), "other": r.get("sonstiges", []), "dir": c["dir"]})

    tasks.sort(key=lambda t: (t["due"] or "9999"))
    exams.sort(key=lambda e: e["datum"])
    # notices from messages (ki task "hinweise"): exam formats go to the exam, the rest becomes a warning
    notes = (read_json(store.system("hinweise.json"), {}) or {}).get("liste", [])
    cname = {int(c_id): c_["name"] for c_id, c_ in (st.get("courses") or {}).items()}
    for h in notes:
        if h["art"] == "pruefungsformat" and h.get("course_id"):
            for e in exams:
                if e["course_id"] == h["course_id"]:
                    e.setdefault("format_hinweise", []).append(h["text"])
    active_notes = []
    for h in notes:
        d = h.get("datum")
        recent = (h.get("erkannt") or "")[:10] >= (today - timedelta(days=3)).isoformat()
        upcoming = d and today <= date.fromisoformat(d) <= today + timedelta(days=7)
        if h["art"] in ("termin_aenderung", "ausfall"):
            # the Canvas calendar already shows moved/cancelled sessions -> only mention when it matters now
            if not (d and today <= date.fromisoformat(d) <= today + timedelta(days=1)):
                continue
        if h["art"] != "pruefungsformat" and (upcoming or (recent and (not d or date.fromisoformat(d) >= today))):
            active_notes.append({"type": "hinweis", "art": h["art"], "course": cname.get(h.get("course_id"), ""),
                                 "title": h["text"], "title_en": h.get("text_en"), "datum": d, "quelle": h.get("quelle")})

    # Belastung (next 10 weeks, Monday-based)
    monday = today - timedelta(days=today.weekday())
    load = []
    for w in range(10):
        ws, we = monday + timedelta(weeks=w), monday + timedelta(weeks=w, days=6)
        items = [t for t in tasks if t["due"] and ws <= date.fromisoformat(t["due"][:10]) <= we]
        exs = [e for e in exams if ws <= date.fromisoformat(e["datum"]) <= we]
        score = sum(2 if t["group_weight"] >= 15 else 1 for t in items) + 3 * len(exs)
        load.append({"week_start": ws.isoformat(), "score": score, "tasks": len(items), "exams": len(exs)})

    # Warnungen (Ableitung 5)
    for c in courses:
        if c["absence_status"] in ("ueber", "grenze"):
            warnings.append({"type": "absence", "course": c["name"], "status": c["absence_status"], "pct": c["absence_pct"],
                             "next_class": c["next_class"]})
    for t in tasks:
        if t["missing"]:
            warnings.append({"type": "missing", "course": t["course"], "action": t["action"]})
        elif t["due"] and (date.fromisoformat(t["due"][:10]) - today).days <= 1:
            warnings.append({"type": "due_soon", "course": t["course"], "action": t["action"], "action_en": t.get("action_en"), "due": t["due"]})
    warnings += active_notes
    erasmus = [a for a in anns if a.get("aktuell") and a.get("erasmus") and a.get("datum") and
               (today - date.fromisoformat(a["datum"])).days <= 14 and a.get("fach") != "duplikat"]
    for a in erasmus:
        warnings.append({"type": "erasmus", "title": a["titel"], "link": a["link"]})

    days_sorted = sorted(all_days)
    sem_start = days_sorted[0] - timedelta(days=days_sorted[0].weekday()) if days_sorted else today
    sem_end = days_sorted[-1] if days_sorted else today
    lage = {"generated": now.isoformat(timespec="seconds"), "today": today.isoformat(), "language": lang,
            "semester": {"start": sem_start.isoformat(), "end": sem_end.isoformat(),
                         "week": (today - sem_start).days // 7 + 1, "weeks": (sem_end - sem_start).days // 7 + 1},
            "kalender": kal.get("zeitraeume", []), "kalender_quelle": kal.get("quelle"),
            "attendance_stand": att.get("stand"), "courses": courses, "tasks": tasks, "exams": exams, "load": load,
            "warnings": warnings, "erasmus": erasmus,
            "submissions": _submission_counts(store, st)}
    write_json(store.system("lage.json"), lage)
    _write_markdown(store, lage, st)
    log(f"  Lage: {len(courses)} Kurse · {len(tasks)} Aufgaben · {len(exams)} Prüfungen · {len(warnings)} Warnungen")
    return lage


def _submission_counts(store: Store, st: dict) -> dict:
    cnt = defaultdict(int)
    for cid, c in (st.get("courses") or {}).items():
        if c.get("info"):
            continue
        for g in read_json(store.raw(cid, "assignment_groups.json"), []) or []:
            for a in g.get("assignments", []):
                s = a.get("submission") or {}
                if s.get("missing"):
                    cnt["missing"] += 1
                elif s.get("workflow_state") == "graded":
                    cnt["graded"] += 1
                elif s.get("workflow_state") in ("submitted", "pending_review"):
                    cnt["submitted"] += 1
                else:
                    cnt["open"] += 1
    return dict(cnt)


def _fmt_date(iso: str | None) -> str:
    return datetime.fromisoformat(iso).strftime("%d.%m.%Y %H:%M") if iso else "–"


def _write_markdown(store: Store, lage: dict, st: dict) -> None:
    stamp = lage["today"]
    # layer 3: course profiles
    for c in lage["courses"]:
        rule = c["absence_rule"] or {}
        lines = [f"# Kursprofil – {c['name']}", "",
                 "## A Stammdaten", f"- Lehrkraft: {', '.join(c['teachers']) or 'unbekannt'}",
                 f"- Kurstage: {c['days_total']} (vorbei: {c['days_past']}) · nächste Sitzung: "
                 f"{_fmt_date(c['next_class']['start']) + ' · ' + (c['next_class']['room'] or '') if c['next_class'] else '–'}",
                 "", "## B Bewertung",
                 *(f"- {k}: {v} %" for k, v in (c["weights"] or {}).items()),
                 f"- Canvas rechnet gewichtet: {'ja' if c['canvas_weighted'] else 'nein (Canvas-Prozent ≠ echte Note)'}",
                 f"- Bestehensgrenzen: {c['pass_rules']['wortlaut'] + ' (' + c['pass_rules']['gilt_fuer'] + ')' if c['pass_rules'] else '– (Schicht 2 gilt)'}",
                 "", "## C Anwesenheit", f"- Schwellen: {rule.get('schwellen', 'unbekannt')}",
                 f"- Folge: {rule.get('folge', 'unbekannt')}", f"- Wortlaut: „{rule.get('wortlaut', '–')}“",
                 "- Erfassung: Roll Call", "", "## D Prüfungen",
                 *(f"- {e['art']}: {e.get('datum') or 'unbekannt (Student Guide)'} · {e.get('format', '')}" for e in c["exams"]),
                 "", "## E Fristen", f"→ `aufgaben.md`", "", "## F Kursregeln",
                 f"- Peer Review: {c['peer_review'] or '–'}", *(f"- {o}" for o in c["other"]),
                 "", "## G Material", "→ `dateien/` (Volltext + Link) · `ankuendigungen/`",
                 "", "## H Verwaltung", "- Quellen: Canvas (Kurs, Aufgaben, Kalender), Syllabus, Syllabus-Datei · Regeln = KI-Schritt (abgeleitet)"]
        from pathlib import Path
        write_md(store.resolve(c["dir"]) / "kursprofil.md", {"schicht": 3, "kurs": c["name"], "canvas_id": c["id"], "art": "gemessen + abgeleitet",
                                                    "stand": stamp}, "\n".join(lines))
    # layer 4: derived figures
    L = [f"# Ableitungen (Stand {stamp})", "", "## Fehlzeiten (Tage)", "| Kurs | abwesend / Kurstage | Stand | Puffer | Folge |", "|---|---|---|---|---|"]
    for c in sorted(lage["courses"], key=lambda c: -(c["absence_pct"] or 0)):
        L.append(f"| {c['name']} | {c['absent']} / {c['days_total']} | {c['absence_pct']} % | {c['buffer_days']} Tage | {(c['absence_rule'] or {}).get('folge', '–')} |")
    L += ["", "## Note pro Fach (gewichtet, 0–20)", "| Kurs | Note | Grundlage |", "|---|---|---|"]
    for c in lage["courses"]:
        basis = "; ".join("{} {:g}/{:g}".format(p["name"], p["score"], p["points"]) for p in c["grade_parts"])
        L.append(f"| {c['name']} | {c['grade20'] if c['grade20'] is not None else '–'} | {basis or 'noch keine Note freigegeben'} |")
    L += ["", "## Zu tun", "| Frist | Kurs | Was zu tun ist |", "|---|---|---|"]
    for t in lage["tasks"]:
        L.append(f"| {'FEHLT' if t['missing'] else _fmt_date(t['due'])} | {t['course']} | {t['action']} |")
    L += ["", "## Belastung (nächste 10 Wochen)", *(f"- Woche ab {w['week_start']}: {'█' * w['score'] or '·'} ({w['tasks']} Fristen, {w['exams']} Prüfungen)" for w in lage["load"])]
    write_md(store.student("ableitungen.md"), {"schicht": 4, "art": "abgeleitet", "stand": stamp}, "\n".join(L))
