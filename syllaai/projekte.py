"""Group projects as the user sees them – one place for dashboard, briefing and the context page.

projekte.json holds what the AI (or a person) wrote down once. Three things are added on every read, never stored:
- presentation dates from the school's exam schedule (lage.json "termine")
- the team from the Canvas group of that course (measured) instead of "Team: unknown"
- open questions ("unbekannt") the user has ticked off: key `frage:<projekt>:<text>` in 4_student/erledigt.json
"""
from __future__ import annotations

from .storage import Store, read_json


def laden(store: Store) -> dict:
    """projekte.json with the team filled in from Canvas groups. Always has a 'projekte' list."""
    proj = read_json(store.system("projekte.json"), {}) or {}
    proj.setdefault("projekte", [])
    teams = read_json(store.raw("groups.json"), []) or []
    for p in proj["projekte"]:
        p.setdefault("unbekannt", [])
        if _einzelarbeit(store, p):                  # Canvas says: handed in alone – the course team is not its team
            p["unbekannt"] = [u for u in p["unbekannt"] if u.strip().lower() != "team"]
            continue
        g = next((t for t in teams if isinstance(t, dict) and t.get("course_id") == p.get("course_id") and t.get("mitglieder")), None)
        if g and not p.get("team"):
            p["team"] = g["mitglieder"]
            p["team_quelle"] = f"Canvas-Gruppe „{g['name']}“"
        if p.get("team"):                            # a known team is not an open question
            p["unbekannt"] = [u for u in p["unbekannt"] if u.strip().lower() != "team"]
    # dates the school's exam schedule (or the Canvas calendar) gives for a course – a final team presentation is a
    # project date. Added to the one project of that course, unless the project already names that day.
    lage = read_json(store.system("lage.json"), {}) or {}
    for t in lage.get("termine") or []:
        ps = [p for p in proj["projekte"] if p.get("course_id") == t.get("course_id")]
        if len(ps) != 1 or t.get("art") != "praesentation":
            continue
        p = ps[0]
        p.setdefault("termine", [])
        if not any(str(x.get("datum") or "")[:10] == t["datum"] for x in p["termine"]) and str(p.get("frist") or "")[:10] != t["datum"]:
            woher = "Prüfungsplan" if t.get("quelle") == "pruefungsplan" else "Canvas-Kalender"
            p["termine"].append({"datum": t["datum"], "was": f"{t['text']}{', ' + t['zeit'] if t.get('zeit') else ''} ({woher})"})
    return proj


def _einzelarbeit(store: Store, p: dict) -> bool:
    """The project hangs on a Canvas assignment that is not a group assignment (e.g. a self-reflection kept as a
    project because of its steps). Unknown assignment or no assignment: not decided here."""
    if not p.get("task_id") or p.get("team"):
        return False
    for g in read_json(store.raw(str(p.get("course_id")), "assignment_groups.json"), []) or []:
        for a in (g.get("assignments") or []) if isinstance(g, dict) else []:
            if a.get("id") == p["task_id"]:
                return not a.get("group_category_id")
    return False


def frage_key(p: dict, text: str) -> str:
    return f"frage:{p.get('id')}:{text}"


def offene_fragen(p: dict, done: dict) -> list[str]:
    """Open questions of a project the user has not ticked off (✓ answered / ✕ not relevant)."""
    return [u for u in p.get("unbekannt") or [] if not done.get(frage_key(p, u))]
