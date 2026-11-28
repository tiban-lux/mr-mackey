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

from . import pruefung
from .crawl import local
from .storage import Store, read_json, write_json, write_md

TZ = ZoneInfo("Europe/Luxembourg")
HAND_IN = ("online_upload", "online_text_entry", "online_url", "media_recording")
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
    groups = groups if isinstance(groups, list) else []
    rows = []                                        # one released score each
    for gi, g in enumerate(groups):
        w = g.get("group_weight") or 0
        for a in g.get("assignments", []):
            s = a.get("submission") or {}
            if s.get("score") is None or not s.get("posted_at") or "mitigating" in a.get("name", "").lower():
                continue
            pp, assumed = a.get("points_possible") or 0, False
            if not pp > 0:
                # external tools (New Quizzes) report 0 possible points. An exam score on the 0–20 scale is still a
                # grade; anything else with 0 points is a completion marker (score 0 or 1), not a grade.
                if not (pruefung.kind(a.get("name"))[0] and 0 < s["score"] <= 20):
                    continue
                pp, assumed = 20.0, True
            rows.append({"gi": gi, "w": w, "name": a["name"], "score": s["score"], "pp": pp, "assumed": assumed})
    # an exam filed in a group without weight (seen: the mid-term under "Attendance") counts for the weighted group
    # named like it – only if exactly one such group exists and it holds no released score itself
    used = {r["gi"] for r in rows}
    for r in rows:
        k = pruefung.kind(r["name"])
        if r["w"] > 0 or not k[0]:
            continue
        home = [i for i, g in enumerate(groups) if (g.get("group_weight") or 0) > 0 and i not in used
                and pruefung._fits(k, pruefung.kind(g.get("name")))]
        if len(home) == 1:
            r.update(gi=home[0], w=groups[home[0]]["group_weight"], moved=True)
    num = den = 0.0
    parts = []
    for gi, g in enumerate(groups):
        mine = [r for r in rows if r["gi"] == gi]
        w = next((r["w"] for r in mine), g.get("group_weight") or 0)
        for r in mine:
            parts.append({"name": r["name"], "score": r["score"], "points": r["pp"], "group": g["name"], "weight": w,
                          **({"angenommen": True} if r["assumed"] else {})})
        pp = sum(r["pp"] for r in mine)
        if w > 0 and pp > 0:
            num += w * sum(r["score"] for r in mine) / pp; den += w
    return {"grade20": round(num / den * 20, 1) if den else None, "basis_weight": den, "parts": parts}


MONTHS = {m: i + 1 for i, names in enumerate((("jan", "january", "januar"), ("feb", "february", "februar"), ("mar", "march", "märz", "maerz"),
          ("apr", "april"), ("may", "mai"), ("jun", "june", "juni"), ("jul", "july", "juli"), ("aug", "august"),
          ("sep", "sept", "september"), ("oct", "october", "okt", "oktober"), ("nov", "november"),
          ("dec", "december", "dez", "dezember"))) for m in names}


def event_date(title: str, posted: str | None) -> date | None:
    """The day an announcement title names ("– 26 November", "3 December at …", "(24/11)"); year from the posting date.
    None when the title names no day – then nothing is assumed."""
    import re
    try:
        base = date.fromisoformat((posted or "")[:10])
    except ValueError:
        return None
    t = title or ""
    dm = None
    for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\.?\s+([A-Za-zäÄ]{3,9})\b", t):      # "26 November"
        if MONTHS.get(m.group(2).lower()):
            dm = (int(m.group(1)), MONTHS[m.group(2).lower()])
            break
    if not dm:
        for m in re.finditer(r"\b([A-Za-zäÄ]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?\b", t):      # "November 26"
            if MONTHS.get(m.group(1).lower()):
                dm = (int(m.group(2)), MONTHS[m.group(1).lower()])
                break
    if not dm:
        m = re.search(r"\(\s*(\d{1,2})[./](\d{1,2})\.?\s*\)", t)                           # "(24/11)" – only in brackets
        dm = (int(m.group(1)), int(m.group(2))) if m else None
    if not dm:
        return None
    for year in (base.year, base.year + 1):
        try:
            d = date(year, dm[1], dm[0])
        except (ValueError, TypeError):
            return None
        if d >= base - timedelta(days=30):           # "24/11" posted in December means next year
            return d
    return None


IN_CLASS = r"präsentier|präsentation|presentation|present\b|presenting|in der klasse|vor der klasse|im kurs|im unterricht|in class|in-class|workshop"


def _dates_in_class(text: str, year: int) -> list[date]:
    """Dates a text gives for something that happens IN class ("am 15.12.2026 in der Klasse präsentieren")."""
    import re
    out = []
    for m in re.finditer(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})?|(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", text or ""):
        around = text[max(0, m.start() - 30):m.start()] + " | " + text[m.end():m.end() + 45]
        if not re.search(IN_CLASS, around, re.I):
            continue
        try:
            out.append(date(int(m.group(4)), int(m.group(5)), int(m.group(6))) if m.group(4)
                       else date(int(m.group(3) or year), int(m.group(2)), int(m.group(1))))
        except ValueError:
            pass
    return out


def class_date_notes(courses: list, tasks: list, exams: list, projekte: list, today: date) -> list[dict]:
    """A date for something in class (presentation, exam) on a day without a session in the Canvas calendar is a
    contradiction between two sources – shown, never silently resolved (seen: assignment text 15.12., classes 16./17.12.)."""
    import re
    by = {c["id"]: c for c in courses}
    cand: list[tuple[int, date, str]] = []           # (course_id, day, what)
    for t in tasks:
        year = int((t.get("due") or str(today.year))[:4])
        for d in _dates_in_class(t.get("action") or "", year):
            if d.isoformat() != (t.get("due") or "")[:10]:
                cand.append((t["course_id"], d, t.get("title") or ""))
    for p in projekte:
        for x in p.get("termine") or []:
            if x.get("datum") and re.search(IN_CLASS, x.get("was") or "", re.I):
                cand.append((p.get("course_id"), date.fromisoformat(x["datum"][:10]), p.get("titel") or ""))
        for s_ in p.get("schritte") or []:
            if s_.get("frist") and re.search(IN_CLASS, s_.get("text") or "", re.I):
                cand.append((p.get("course_id"), date.fromisoformat(s_["frist"][:10]), p.get("titel") or ""))
    for e in exams:
        if e.get("datum") and not e.get("ungefaehr"):
            cand.append((e["course_id"], date.fromisoformat(e["datum"]), e.get("art") or ""))
    notes, seen = [], set()
    for cid, d, what in cand:
        c = by.get(cid)
        if not c or (cid, d) in seen or d < today:
            continue
        days_all = sorted({datetime.fromisoformat(s_["start"]).date() for s_ in c.get("sessions", [])})
        days = sorted({datetime.fromisoformat(s_["start"]).date() for s_ in c.get("sessions", []) if not s_.get("optional")})
        if not days or not days[0] <= d <= days[-1] or d in days_all:
            continue                                 # outside the teaching weeks (exam period) or a normal class day
        seen.add((cid, d))
        near = [x for x in days if x > d][:2] or [x for x in days if x < d][-1:]
        nxt = ", ".join(f"{x:%d.%m.}" for x in near)
        notes.append({"type": "hinweis", "art": "widerspruch", "course": c["name"], "datum": d.isoformat(),
                      "title": f"{c['name']} – „{what}“: Für den {d:%d.%m.} ist etwas im Unterricht angesetzt, laut Canvas-Kalender "
                               f"ist an dem Tag aber kein Unterricht. Nächste Sitzungen: {nxt} – bitte klären.",
                      "title_en": f"{c['name']} – “{what}”: something in class is set for {d:%d %b}, but the Canvas calendar has "
                                  f"no class that day. Sessions nearby: {nxt} – please check."})
    return notes


def erasmus_items(anns: list, today: date) -> list[dict]:
    """Current Erasmus-relevant announcements: one per event (the newest reminder), none for events already over."""
    import re
    best: dict[str, dict] = {}
    for a in anns:
        if not (a.get("aktuell") and a.get("erasmus") and a.get("datum")) or a.get("fach") == "duplikat":
            continue
        if (today - date.fromisoformat(a["datum"])).days > 14:
            continue
        ev = event_date(a.get("titel") or "", a["datum"])
        if ev and ev < today:
            continue
        k = " ".join(re.findall(r"[a-z0-9]+", re.sub(r"(?i)^\W*(final\s+)?reminder\W*", "", a.get("titel") or "").lower()))
        if k not in best or a["datum"] > best[k]["datum"]:
            best[k] = {**a, **({"event": ev.isoformat()} if ev else {})}
    return sorted(best.values(), key=lambda a: a["datum"])


def run(store: Store, today: date | None = None, log=print) -> dict:
    today = today or datetime.now(TZ).date()
    now = datetime.now(TZ)
    st = store.state()
    rules = read_json(store.system("kursregeln.json"), {}) or {}
    actions = read_json(store.system("handlungen.json"), {}) or {}
    att = (read_json(store.system("anwesenheit.json"), {}) or {})
    anns = read_json(store.system("announcements.json"), []) or []
    settings = read_json(store.system("settings.json"), {}) or {}
    done = read_json(store.student("erledigt.json"), {}) or {}          # the user's ✓/✕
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
                # a real hand-in that counts for the grade but has no date in Canvas (seen: a 20 % self-reflection)
                # was invisible – it is listed as "no date" instead of not at all
                undated = (not due and not missing and sub.get("workflow_state") == "unsubmitted"
                           and any(t in HAND_IN for t in types)
                           and ((asg.get("points_possible") or 0) > 0 or (grp.get("group_weight") or 0) > 0)
                           and not pruefung.NOT_AN_EXAM.search(asg.get("name", "")))
                if not (open_ or missing or undated):
                    continue
                act = (actions.get(str(asg["id"])) or {}).get(lang) or f"{asg['name']} – {', '.join(SUB_LABEL.get(t, t) for t in types)}"
                tasks.append({"course_id": int(cid), "course": c["name"], "id": asg["id"], "title": asg["name"],
                              "action": act, "action_en": (actions.get(str(asg["id"])) or {}).get("en") or act, "due": due.isoformat() if due else None, "missing": missing,
                              "weight_group": grp["name"], "group_weight": grp.get("group_weight") or 0,
                              "link": asg.get("html_url"), **({"undated": True} if undated else {})})
        cex = r.get("pruefungen", [])
        for ex in cex:
            if cancelled(ex):
                ex["entfaellt"] = True               # shown as a note on the course page, never as an exam
                continue
            ev = pruefung.written(ex, pruefung.candidates(ex, groups), now)
            if ev:                                   # Canvas shows it is over (graded / hand-in date passed)
                ex.update({"geschrieben": True, "canvas": ev["quelle"]})
                if ev["note"]:
                    ex["note"] = ev["note"]
                if not ex.get("datum") and ev["datum"]:
                    ex["datum"] = ev["datum"]
        own = []
        for ex in cex:
            if ex.get("entfaellt"):
                continue
            ex["key"] = pruefung.key(cid, ex, cex)
            mark = pruefung.status(done, ex["key"])
            if mark:
                ex["status"] = mark                  # ✓/✕ by the user: off every list, the chart and the briefing
            if mark or ex.get("geschrieben"):
                continue
            if ex.get("datum") and date.fromisoformat(ex["datum"]) >= today:
                own.append({"course_id": int(cid), "course": c["name"], **ex})
            elif not ex.get("datum") and exam_weeks and not pruefung.is_midterm(ex.get("art")):
                # rule 6: no exact date -> approximate from the university calendar, clearly marked.
                # Never for mid-terms: they are held during the teaching weeks, not in the final exam period.
                ex.update({"datum": exam_weeks[0], "ungefaehr": True, "zeitraum": [exam_weeks[0], exam_weeks[1]]})
                own.append({"course_id": int(cid), "course": c["name"], **ex})
        exams += own
        for t in tasks:                              # a hand-in that IS the exam of that day counts once in the workload
            if t["course_id"] == int(cid):
                e = pruefung.task_exam(t["weight_group"], t["title"], t["due"], own)
                if e:
                    t["exam_key"] = e["key"]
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
    pruefung.spread(exams)
    # notices from messages (ki task "hinweise"): exam formats go to the exam, the rest becomes a warning
    notes = (read_json(store.system("hinweise.json"), {}) or {}).get("liste", [])
    cname = {int(c_id): c_["name"] for c_id, c_ in (st.get("courses") or {}).items()}
    for h in notes:
        if h["art"] == "pruefungsformat" and h.get("course_id"):
            # a note about the mid-term belongs to the mid-term only (it was shown under the final once the mid-term was over)
            tk = set(pruefung.tokens(h.get("text")))
            fin = bool({"final", "finals"} & tk)
            only = "midterm" if "midterm" in tk and not fin else "final" if fin and "midterm" not in tk else None
            for e in exams:
                if e["course_id"] == h["course_id"] and (only is None or pruefung.kind(e.get("art"))[0] == only):
                    e.setdefault("format_hinweise", []).append(h["text"])
    by_key = {e.get("key"): e for e in exams}
    for c in courses:                                # the course page lists the rule entries: give them the notes too
        for e in c["exams"]:
            hit = by_key.get(e.get("key"))
            if hit and hit.get("format_hinweise") and e.get("datum") == hit.get("datum"):
                e["format_hinweise"] = hit["format_hinweise"]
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
    projekte = (read_json(store.system("projekte.json"), {}) or {}).get("projekte", [])
    try:
        active_notes += class_date_notes(courses, tasks, exams, projekte, today)
    except (KeyError, ValueError, TypeError) as e:   # odd hand-made project data must never stop the run
        log(f"  Termin-Abgleich übersprungen: {e!r}")

    # Belastung (next 10 weeks, Monday-based)
    monday = today - timedelta(days=today.weekday())
    load = []
    for w in range(10):
        ws, we = monday + timedelta(weeks=w), monday + timedelta(weeks=w, days=6)
        items = [t for t in tasks if t["due"] and ws <= date.fromisoformat(t["due"][:10]) <= we
                 and not done.get(f"task:{t['id']}") and not t.get("exam_key")]
        exs = [e for e in exams if ws <= date.fromisoformat(e.get("verteilt") or e["datum"]) <= we]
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
    erasmus = erasmus_items(anns, today)
    for a in erasmus:
        warnings.append({"type": "erasmus", "title": a["titel"], "link": a["link"], **({"datum": a["event"]} if a.get("event") else {})})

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
