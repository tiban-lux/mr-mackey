"""Etappe 2 – first run along the exploration path E0–E3 (architecture 05_Erkundungsweg).

E0 account · E1 course list (status, new courses, info course) · E2 tabs · E3 element lists.
Read-only. Raw JSON -> _system/raw/, readable Markdown -> 3_kurse/<course>/ and 2_hochschule/.
"""
from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timezone
from pathlib import Path

from .canvas import Canvas
from .storage import Store, safe_name, write_json, write_md, read_json

TZ_NAME = "Europe/Luxembourg"


def strip_html(h: str | None) -> str:
    t = re.sub(r"<(br|/p|/li|/tr|/h\d)[^>]*>", "\n", h or "", flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def short_course_name(full: str) -> str:
    """'BiB3_Semester1_IT Skills for Business_Naveen Sharma' -> 'IT Skills for Business'."""
    parts = [p.strip() for p in full.strip().split("_") if p.strip()]
    if len(parts) >= 4 and re.match(r"(?i)semester", parts[1]):
        return parts[2]
    return full.strip()


# a subject with "info" in its name is a teaching course, not the school's info course: as an info course it got no
# rules, no study material and no projects
INFO_FACH = re.compile(r"(?i)informati(k|cs|que)|information (systems?|technolog|management|security|science|literacy)|"
                       r"infograph|infrastructur")


def is_info_course(c: dict) -> bool:
    name = c.get("name", "")
    return bool(re.search(r"(?i)student guide|info|orientation", name)) and not INFO_FACH.search(name)


def fingerprint(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def local(dt_iso: str | None):
    if not dt_iso:
        return None
    from zoneinfo import ZoneInfo
    return datetime.fromisoformat(dt_iso.replace("Z", "+00:00")).astimezone(ZoneInfo(TZ_NAME))


def is_current(course: dict, events, groups, academic_start: str) -> bool:
    """A course of THIS academic year: it has classes in the calendar, a hand-in due, or was created this year.
    Schools often leave last year's courses open in Canvas (seen on a second-year account: old courses were read first
    and used up the AI time of the first run) – those have none of the three and are left out."""
    if isinstance(events, list) and events:
        return True                                   # events are fetched for the academic year only
    for g in groups if isinstance(groups, list) else []:
        for a in g.get("assignments") or []:
            sub = a.get("submission") or {}
            if any(str(d or "")[:10] >= academic_start for d in (a.get("due_at"), sub.get("submitted_at"), sub.get("graded_at"))):
                return True
    return str(course.get("created_at") or "")[:10] >= academic_start


def save_colors(cv, store: Store) -> int:
    """The user's course colours from the Canvas dashboard -> _system/raw/colors.json. An unusable answer keeps the
    colours of the last run (colours are decoration – they never stop a run)."""
    from . import farben
    cols = farben.from_canvas(cv.get_all("users/self/colors"))
    if cols:
        write_json(store.raw("colors.json"), cols)
    return len(cols)


def run(cv: Canvas, store: Store, academic_start: str | None = None, log=print) -> dict:
    from .storage import academic_year
    academic_start, academic_end = (academic_start, academic_year()[1]) if academic_start else academic_year()
    st = store.state()
    report = {"started": datetime.now().isoformat(timespec="seconds"), "new_courses": [], "invited": [],
              "courses": {}, "changed_syllabus": [], "alte_kurse": []}

    # E0 account ---------------------------------------------------------
    profile = cv.get("users/self/profile")
    account = {"time_zone": profile.get("time_zone"), "locale": profile.get("effective_locale") or profile.get("locale"),
               "calendar_ics": (profile.get("calendar") or {}).get("ics")}
    write_json(store.raw("account.json"), account)
    unread = cv.get_all("conversations/unread_count")
    todo = cv.get_all("users/self/todo")
    write_json(store.raw("todo.json"), todo)
    report["farben"] = save_colors(cv, store)
    report["inbox_unread"] = int((unread or {}).get("unread_count", 0)) if isinstance(unread, dict) else 0

    # E1 course list -----------------------------------------------------
    enr = cv.get_all("users/self/enrollments", {"state[]": ["active", "invited", "creation_pending"]})
    # only courses the user is enrolled in NOW (concluded ones are history, not work)
    courses = cv.get_all("courses", {"include[]": ["term", "teachers", "syllabus_body"],
                                     "enrollment_state": "active", "state[]": ["available"]})
    write_json(store.raw("enrollments.json"), enr)
    by_id = {c["id"]: c for c in courses if isinstance(courses, list) and "name" in c}
    known = set(st.get("known_courses", []))
    for e in enr if isinstance(enr, list) else []:
        if e.get("enrollment_state") in ("invited", "creation_pending"):
            report["invited"].append(e.get("course_id"))
    for cid in by_id:
        if known and cid not in known:
            report["new_courses"].append(cid)
    st["known_courses"] = sorted(by_id)

    uni = (account.get("calendar_ics") or "lsb").split("//")[-1].split(".")[0].upper()
    settings = read_json(store.system("settings.json"), {}) or {}
    uni = (settings.get("layer2") or {}).get("university") or uni

    for cid, c in by_id.items():
        info = is_info_course(c)
        name = c["name"].strip() if info else short_course_name(c["name"])
        base = store.uni_dir(uni) / "student_guide" if info else store.course_dir(name)
        raw = store.raw(str(cid))
        log(f"  · {name}")

        # E3 element lists (the two that tell whether the course belongs to this year come first) ----------
        groups = cv.get_all(f"courses/{cid}/assignment_groups", {"include[]": ["assignments", "submission"]})
        events = cv.get_all("calendar_events", {"type": "event", "context_codes[]": f"course_{cid}",
                                                "start_date": academic_start, "end_date": academic_end})
        if not info and not is_current(c, events, groups, academic_start):
            report["alte_kurse"].append(name)
            log(f"    (nicht aus diesem Studienjahr – übersprungen)")
            continue

        # E2 tabs --------------------------------------------------------
        tabs = cv.get_all(f"courses/{cid}/tabs")
        tab_ids = {t["id"] for t in tabs} if isinstance(tabs, list) else set()
        ann = cv.get_all(f"courses/{cid}/discussion_topics", {"only_announcements": "true", "start_date": academic_start})
        files = cv.get_all(f"courses/{cid}/files")
        modules = cv.get_all(f"courses/{cid}/modules", {"include[]": ["items"]}) if "modules" in tab_ids or info else []
        pages = cv.get_all(f"courses/{cid}/pages")
        groups_me = []
        data = {"course": {k: c.get(k) for k in ("id", "name", "course_code", "start_at", "end_at", "created_at", "time_zone",
                                                 "apply_assignment_group_weights", "teachers", "term")},
                "tabs": tabs, "assignment_groups": groups, "events": events, "announcements": ann,
                "files": files, "modules": modules, "pages": pages, "groups": groups_me}
        for k, v in data.items():
            write_json(raw / f"{k}.json", v)

        # syllabus (fingerprint, rule 8) --------------------------------
        syl_text = strip_html(c.get("syllabus_body"))
        fp = fingerprint(syl_text)
        old_fp = (st.get("syllabus_fp") or {}).get(str(cid))
        if old_fp and old_fp != fp:
            report["changed_syllabus"].append(cid)
        st.setdefault("syllabus_fp", {})[str(cid)] = fp
        if not info:
            write_md(base / "syllabus.md", {"schicht": 3, "kurs": name, "canvas_id": cid, "quelle": "Canvas Syllabus",
                                            "fingerabdruck": fp, "stand": datetime.now().date().isoformat()},
                     f"# Syllabus – {name}\n\n{syl_text or '_(leer)_'}")

        # assignments -> aufgaben.md ----------------------------------
        if not info and isinstance(groups, list):
            rows = []
            for g in groups:
                for a in g.get("assignments", []):
                    s = a.get("submission") or {}
                    due = local(a.get("due_at"))
                    rows.append((due.isoformat() if due else "9999", a, g, s, due))
            rows.sort(key=lambda r: r[0])
            body = [f"# Aufgaben – {name}", "", "| Frist | Aufgabe | Gruppe (Gewicht) | Punkte | Abgabeart | Status |",
                    "|---|---|---|---|---|---|"]
            for _, a, g, s, due in rows:
                status = "fehlt" if s.get("missing") else (s.get("workflow_state") or "–")
                body.append(f"| {due.strftime('%d.%m.%Y %H:%M') if due else 'ohne Frist'} | [{a['name']}]({a.get('html_url','')}) | "
                            f"{g['name']} ({g.get('group_weight') or 0:g} %) | {a.get('points_possible') if a.get('points_possible') is not None else '–'} | "
                            f"{', '.join(a.get('submission_types') or [])} | {status} |")
            write_md(base / "aufgaben.md", {"schicht": 3, "kurs": name, "canvas_id": cid, "quelle": "Canvas Assignments",
                                            "stand": datetime.now().date().isoformat()}, "\n".join(body))

        # announcements -> ankuendigungen/ ------------------------------
        adir = base / "ankuendigungen"
        for a in ann if isinstance(ann, list) else []:
            d = local(a.get("posted_at") or a.get("created_at"))
            fn = f"{d.strftime('%Y-%m-%d') if d else '0000-00-00'}_{safe_name(a.get('title',''), 60)}.md"
            p = adir / fn
            if not p.exists():
                write_md(p, {"schicht": 2 if info else 3, "kurs": name, "canvas_id": a["id"], "datum": d.isoformat() if d else None,
                             "quelle": a.get("html_url"), "fach": None},
                         f"# {a.get('title','')}\n\n{strip_html(a.get('message'))}")
        report["courses"][cid] = {"name": name, "info": info, "dir": store.rel(base), "assignments": sum(len(g.get('assignments', [])) for g in groups) if isinstance(groups, list) else 0,
                                  "events": len(events) if isinstance(events, list) else 0,
                                  "announcements": len(ann) if isinstance(ann, list) else 0,
                                  "files": len(files) if isinstance(files, list) else 0}

    # own groups (teams of group projects) – members only for the user's own groups ---------
    grp = cv.get_all("users/self/groups")
    teams = []
    for g in grp if isinstance(grp, list) else []:
        if g.get("course_id") and int(g["course_id"]) not in report["courses"]:
            continue
        m = cv.get_all(f"groups/{g['id']}/users")
        teams.append({"id": g["id"], "name": (g.get("name") or "").strip(), "course_id": g.get("course_id"),
                      "mitglieder": [u.get("name") for u in m] if isinstance(m, list) else None})
    write_json(store.raw("groups.json"), teams)

    # course ended (no longer active in Canvas) -> archive – only after 3 runs in a row without it,
    # and never when Canvas returned no courses at all (outage must not archive everything)
    prev = st.get("courses") or {}
    cand = st.setdefault("archiv_kandidaten", {})
    report["archiviert"] = []
    if report["courses"]:
        for cid, c in prev.items():
            if int(cid) in report["courses"] or str(cid) in {str(k) for k in report["courses"]}:
                cand.pop(cid, None)
                continue
            cand[cid] = cand.get(cid, 0) + 1
            if cand[cid] >= 3:
                src = store.resolve(c["dir"])
                if src.exists() and "3_kurse" in src.parts:
                    dst = store.root / "archiv" / datetime.now().strftime("%Y-%m") / src.name
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    import shutil
                    shutil.move(str(src), str(dst))
                st.setdefault("archiv", {})[cid] = {"name": c.get("name"), "seit": datetime.now().date().isoformat()}
                report["archiviert"].append(c.get("name"))
                cand.pop(cid, None)
            else:
                report["courses"][int(cid)] = c          # keep it visible until it is really gone
    st["last_crawl"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    st["courses"] = {str(k): v for k, v in report["courses"].items()}
    store.save_state(st)
    report["requests"] = cv.requests_made
    write_json(store.system("last_run.json"), report)
    return report
