"""Submission check (architecture 10: "Abgabe-Check – Entwurf vs. Anforderungen").

On demand from the dashboard: the student picks one of their own files for an assignment; Claude compares it with
the assignment description, rubric and course rules. Result stored next to the course:
3_kurse/<Kurs>/abgabe_checks/<aufgabe_id>.json (+ .md readable). Claude only READS the file.
"""
from __future__ import annotations

import re
from datetime import datetime

from .storage import Store, read_json, write_json, write_md

SCHEMA = {"type": "object", "required": ["bereit", "erfuellt", "fehlt", "risiken", "fazit"], "properties": {
    "bereit": {"type": "boolean"}, "erfuellt": {"type": "array", "items": {"type": "string"}},
    "fehlt": {"type": "array", "items": {"type": "string"}}, "risiken": {"type": "array", "items": {"type": "string"}},
    "fazit": {"type": "string"}}}


def _assignment(store: Store, cid: str, aid: int) -> dict | None:
    for g in read_json(store.raw(cid, "assignment_groups.json"), []) or []:
        for a in (g.get("assignments") or []) if isinstance(g, dict) else []:
            if a.get("id") == aid:
                return a
    return None


def _strip(s: str | None) -> str:
    import html
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


THIN_DESCRIPTION = 400       # shorter Canvas descriptions rarely contain the real requirements
_STOP = {"the", "and", "for", "part", "teil", "with", "von", "und", "der", "die", "das", "class", "classes", "session"}


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-zäöüß]+", s.lower()) if len(w) >= 3 and w not in _STOP}


def related_files(course_dir, assignment: dict, limit: int = 3) -> list:
    """Course files (converted Canvas files in dateien/) whose name shares ≥ 2 words with the assignment name –
    typically the professor's template or guideline for exactly this assignment (issue #4)."""
    want = _words(assignment.get("name") or "")
    if len(want) < 2:
        return []
    scored = []
    for p in sorted((course_dir / "dateien").glob("*.md"), reverse=True):     # newest version first (date prefix)
        hit = len(want & _words(p.stem.split("_", 1)[-1]))
        if hit >= 2:
            scored.append((hit, p))
    scored.sort(key=lambda t: -t[0])                                            # stable: keeps newest-first within ties
    return [p for _, p in scored[:limit]]


def run(store: Store, cfg, task_id: int, rel_path: str) -> dict:
    from . import ki, ordner
    st = store.state()
    cid = next((c for c in (st.get("courses") or {}) if _assignment(store, c, task_id)), None)
    if not cid:
        return {"ok": False, "fehler": "Aufgabe nicht gefunden"}
    a = _assignment(store, cid, task_id)
    f = ordner.safe_path(cfg, rel_path)
    if not f:
        return {"ok": False, "fehler": "Datei nicht gefunden"}
    rules = (read_json(store.system("kursregeln.json"), {}) or {}).get(cid) or {}
    rubric = [{"kriterium": r.get("description"), "punkte": r.get("points"),
               "stufen": [x.get("description") for x in r.get("ratings") or []]} for r in a.get("rubric") or []]
    lang = (read_json(store.system("settings.json"), {}) or {}).get("language", "de")
    desc = _strip(a.get("description"))
    extra = related_files(store.resolve(st["courses"][cid]["dir"]), a) if len(desc) < THIN_DESCRIPTION else []
    extra_txt = ("\nVorlage/Anleitung der Lehrkraft aus den Kursdateien – gilt als Anforderung, vollständig lesen: "
                 + ", ".join(str(p) for p in extra)
                 + "\nWas die Vorlage ausdrücklich NICHT verlangt (z. B. „muss nicht geteilt werden“), nie als fehlend melden.") if extra else ""
    prompt = f"""Aufgabe: Prüfe den Entwurf des Studierenden gegen die Anforderungen dieser Abgabe – wie eine sorgfältige Lehrkraft,
aber nur anhand der Anforderungen unten (nicht nach eigenem Geschmack). Lies die Datei vollständig: {f}
Abgabe: „{a.get('name')}“ · Frist {a.get('due_at') or 'unbekannt'} · Abgabeart {a.get('submission_types')} · Punkte {a.get('points_possible')}
Beschreibung: {desc[:6000] or '(keine Beschreibung in Canvas)'}{extra_txt}
Bewertungsraster: {rubric or '(keins)'}
Kursregeln (Auszug): {rules.get('sonstiges') or []} · Bestehensgrenze: {rules.get('bestehensgrenzen')}
Gib zurück: erfuellt (Anforderungen, die sichtbar erfüllt sind), fehlt (was fehlt/unvollständig ist – konkret),
risiken (Form, Umfang, Quellen/APA, KI-Kennzeichnung laut LSB-Regel, Frist), fazit (2 Sätze), bereit (true nur wenn nichts Wesentliches fehlt).
Fehlt die Beschreibung, sag das und prüfe nur Form/Umfang/Vollständigkeit. Sprache: {ki.LANG_NAME.get(lang, lang)}."""
    try:
        out, meta = ki.call_claude(prompt, SCHEMA, store.root, tools="Read", add_dirs=[f.parent] + sorted({p.parent for p in extra}), timeout=600)
    except ki.KIError as e:
        return {"ok": False, "fehler": f"{e.kind}: {e.msg}"}
    errs = ki.validate(out, SCHEMA)
    if errs:
        return {"ok": False, "fehler": "; ".join(errs[:3])}
    res = {"ok": True, "aufgabe": a.get("name"), "aufgabe_id": task_id, "datei": rel_path,
           "zeit": datetime.now().isoformat(timespec="seconds"), **out}
    base = store.resolve(st["courses"][cid]["dir"]) / "abgabe_checks"
    write_json(base / f"{task_id}.json", res)
    md = [f"# Abgabe-Check: {a.get('name')}", f"Datei: `{rel_path}` · {res['zeit'][:16].replace('T', ' ')} · "
          + ("✅ bereit" if out["bereit"] else "⚠️ noch nicht bereit"), "", out["fazit"], "",
          "## Erfüllt"] + [f"- {x}" for x in out["erfuellt"]] + ["", "## Fehlt"] + [f"- {x}" for x in out["fehlt"]] \
         + ["", "## Risiken"] + [f"- {x}" for x in out["risiken"]]
    write_md(base / f"{task_id}.md", {"schicht": 3, "art": "Abgabe-Check (KI)", "aufgabe_id": task_id}, "\n".join(md))
    return res


def last(store: Store, task_id: int) -> dict | None:
    for cid, c in (store.state().get("courses") or {}).items():
        p = store.resolve(c["dir"]) / "abgabe_checks" / f"{task_id}.json"
        if p.exists():
            return read_json(p)
    return None
