"""Group projects as the user sees them – one place for dashboard, briefing and the context page.

projekte.json holds what the AI (or a person) wrote down once. Two things are added on every read, never stored:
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
        g = next((t for t in teams if isinstance(t, dict) and t.get("course_id") == p.get("course_id") and t.get("mitglieder")), None)
        if g and not p.get("team"):
            p["team"] = g["mitglieder"]
            p["team_quelle"] = f"Canvas-Gruppe „{g['name']}“"
        if p.get("team"):                            # a known team is not an open question
            p["unbekannt"] = [u for u in p["unbekannt"] if u.strip().lower() != "team"]
    return proj


def frage_key(p: dict, text: str) -> str:
    return f"frage:{p.get('id')}:{text}"


def offene_fragen(p: dict, done: dict) -> list[str]:
    """Open questions of a project the user has not ticked off (✓ answered / ✕ not relevant)."""
    return [u for u in p.get("unbekannt") or [] if not done.get(frage_key(p, u))]
