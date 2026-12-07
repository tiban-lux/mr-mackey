"""Exams: what the syllabus says (kursregeln.json) checked against what Canvas shows and what the user marked.

Three gaps this closes (found 28.11.2026 in real data):
- a mid-term that was already written and graded in Canvas was still shown as an upcoming exam "ca. January",
  because the syllabus has no date for it
- two entries with the same name in one course (session 1 / session 2) shared one ✓/✕ key, and a ✕ on an exam only
  greyed it out on the course page – workload chart, briefing and study plan still counted it
- a hand-in that belongs to an exam on the same day (assignment group "Midterm Exam") counted twice in the workload

No AI here: only names, dates and submission states that Canvas delivers.
"""
from __future__ import annotations

import re
from datetime import date, datetime

EXAM_WORDS = {"exam", "exams", "examination", "test", "klausur", "prüfung", "pruefung", "written", "assessment"}
NOT_AN_EXAM = re.compile(r"(?i)mitigating|peer review|survey|roll call|attendance")


def tokens(s: str | None) -> list[str]:
    s = re.sub(r"mid[\s\-–]*term", "midterm", (s or "").lower())
    return re.findall(r"[a-z0-9äöüß]+", s)


def kind(name: str | None) -> tuple[str | None, str | None]:
    """('midterm' | 'final' | 'exam' | None, number or None) – 'Exam #1' -> ('exam', '1'), 'Mid-Term' -> ('midterm', None).
    'final' needs an exam word next to it ("Final Exam") or to stand alone: "Group Project – Final Presentation"
    is not an exam."""
    tk = tokens(name)
    nr = next((t for t in tk if t.isdigit() and len(t) <= 2), None)
    if "midterm" in tk:
        return "midterm", nr
    if "final" in tk or "finals" in tk:
        rest = [t for t in tk if t not in ("final", "finals", "the")]
        return ("final", nr) if (not rest or EXAM_WORDS & set(rest)) else (None, nr)
    if EXAM_WORDS & set(tk) - {"written", "assessment"}:
        return "exam", nr
    return None, nr


def is_midterm(art: str | None) -> bool:
    return kind(art)[0] == "midterm"


def _fits(want: tuple, have: tuple) -> bool:
    return want[0] is not None and want[0] == have[0] and (want[1] is None or want[1] == have[1])


def candidates(ex: dict, groups: list) -> list[dict]:
    """Canvas assignments that belong to this exam: the assignment group or the assignment itself is named like it.
    Each hit carries '_gruppe' (group name)."""
    want = kind(ex.get("art"))
    out = []
    for g in groups if isinstance(groups, list) else []:
        gk = kind(g.get("name"))
        for a in g.get("assignments", []) or []:
            name = a.get("name") or ""
            if NOT_AN_EXAM.search(name):
                continue
            if _fits(want, gk) or (want[1] is None and _fits(want, kind(name))) or (want[1] and want == kind(name)):
                out.append({**a, "_gruppe": g.get("name")})
    return out


def _local(iso: str | None) -> datetime | None:
    from .crawl import local
    return local(iso)


def grade_text(a: dict) -> str | None:
    sub = a.get("submission") or {}
    if sub.get("score") is None or not sub.get("posted_at"):
        return None
    pp = a.get("points_possible") or 0
    if pp > 0:
        return f"{sub['score']:g} / {pp:g}"
    if 0 < sub["score"] <= 20:                       # external tools report 0 points – LSB scale 0–20 (see briefing.grade_text)
        return f"{sub['score']:g} / 20"
    return None


def written(ex: dict, cands: list[dict], now: datetime) -> dict | None:
    """Evidence that the exam is over: {'datum': 'YYYY-MM-DD' | None, 'note': text | None, 'quelle': assignment name}.
    Only for exams the syllabus gives no (or a past) date for – a fixed future date is never overruled."""
    try:
        if ex.get("datum") and date.fromisoformat(ex["datum"]) >= now.date():
            return None
    except ValueError:
        pass
    best = None
    for a in cands:
        sub = a.get("submission") or {}
        due = _local(a.get("due_at"))
        graded = sub.get("workflow_state") == "graded" or (sub.get("score") is not None and bool(sub.get("posted_at")))
        if due and due > now:
            continue                                  # still ahead (e.g. the hand-in of a later session)
        if not graded and not due:
            continue
        hit = {"datum": due.date().isoformat() if due else None, "note": grade_text(a), "quelle": a.get("name")}
        if best is None or (hit["note"] and not best["note"]) or ((hit["datum"] or "") > (best["datum"] or "") and not best["note"]):
            best = hit
    return best


def key(course_id, ex: dict, same_course: list[dict]) -> str:
    """✓/✕ key (4_student/erledigt.json). Two exams with the same name in one course get the date added."""
    base = f"exam:{course_id}:{ex.get('art')}"
    twins = [e for e in same_course if e.get("art") == ex.get("art")]
    return f"{base}:{ex['datum']}" if len(twins) > 1 and ex.get("datum") else base


def status(done: dict, k: str) -> str | None:
    """Status of an exam key; a mark made before keys carried a date ('exam:<cid>:<art>') still counts."""
    for cand in (k, ":".join(k.split(":")[:3])):
        st = (done.get(cand) or {}).get("status") if isinstance(done.get(cand), dict) else None
        if st:
            return st
    # the rules step names an exam anew on every read ("Exam #2" one day, "Exam 2" the next): a mark made under the
    # other spelling still counts when kind and number are the same (marks that carry a date are for one of two twins)
    part = k.split(":")
    want = kind(part[2]) if len(part) >= 3 else (None, None)
    if want[0] and len(part) == 3:
        for dk, v in done.items():
            dp = str(dk).split(":")
            if len(dp) == 3 and dp[0] == "exam" and dp[1] == part[1] and kind(dp[2]) == want and isinstance(v, dict) and v.get("status"):
                return v["status"]
    return None


def task_exam(task_group: str | None, task_name: str | None, due_iso: str | None, exams: list[dict]) -> dict | None:
    """The exam (same course, same day) this hand-in is part of – so the workload counts the day once."""
    if not due_iso:
        return None
    for e in exams:
        want = kind(e.get("art"))
        if e.get("datum") == due_iso[:10] and not e.get("ungefaehr") and (_fits(want, kind(task_group)) or _fits(want, kind(task_name))):
            return e
    return None


def spread(exams: list[dict]) -> None:
    """Exams without an exact date all sit on the first day of the exam period – for the workload they are spread
    evenly over the period ('verteilt'); the shown date stays 'ca.'."""
    approx = [e for e in exams if e.get("ungefaehr") and e.get("zeitraum")]
    by: dict[tuple, list] = {}
    for e in approx:
        by.setdefault(tuple(e["zeitraum"]), []).append(e)
    for (von, bis), items in by.items():
        try:
            a, b = date.fromisoformat(von), date.fromisoformat(bis)
        except ValueError:
            continue
        span = max(0, (b - a).days)
        for i, e in enumerate(sorted(items, key=lambda x: (x.get("course") or "", x.get("art") or ""))):
            e["verteilt"] = date.fromordinal(a.toordinal() + round(span * (i + 0.5) / len(items))).isoformat()
