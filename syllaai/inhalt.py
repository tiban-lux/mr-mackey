"""Content translation – texts the AI wrote in the user's main language (course rules, project steps, exam formats,
hints, feedback patterns …) are translated once into every other UI language the user chose.

Why here and not in each AI task: the AI writes ONE language (the main language, cheaper, consistent). The dashboard
shows content through one function (esc), which looks each text up in _system/inhalt_<lang>.json
{original: translation}. Keys for ✓/✕ stay on the original, so switching the language never loses a mark.
Only texts without a translation are sent to Claude (incremental); entries no longer used are dropped.
"""
from __future__ import annotations

import json
import re

from .storage import Store, read_json, write_json

# values under these keys are names, ids, dates, paths, enums or original quotes – never translated
SKIP_KEYS = {
    "id", "key", "dir", "pfad", "path", "url", "html_url", "link", "datei", "dateien", "file", "name", "course", "kurs",
    "teachers", "team", "mitglieder", "team_quelle", "room", "geraet", "status", "type", "absence_status", "start", "end",
    "due", "datum", "von", "bis", "zeit", "frist", "sprachen", "language", "ui_tr", "inhalt_tr", "kanal", "lauf", "ki",
    "quellen", "quelle_datei", "code", "wortlaut", "title", "kommentare", "zeitraum", "zeitraeume", "weights",
    "gewichte_syllabus", "load", "beleg", "von_ki", "fp", "grade_parts", "action_en",
    "key", "exam_key", "status", "canvas", "note", "verteilt", "event",      # technical exam fields (0.5.0), never shown as prose
    "noten",                                                                 # grade calculator: Canvas names and numbers only
}
CHUNK = 80

SCHEMA = {"type": "object", "required": ["t"], "properties": {"t": {"type": "array", "items": {"type": "string"}}}}


def _texty(s: str) -> bool:
    s = s.strip()
    if not (2 <= len(s) <= 700) or not re.search(r"[^\W\d_]{3,}", s):
        return False
    if re.match(r"^(https?://|/|[A-Za-z]:\\|\d{4}-\d{2}-\d{2}|\d_[a-z]+/)", s):
        return False
    return True


def _walk(obj, out: set, key: str = "") -> None:
    if key in SKIP_KEYS:
        return
    if isinstance(obj, str):
        if _texty(obj):
            out.add(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _walk(v, out, str(k))
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, out, key)


def collect(store: Store) -> set[str]:
    """All displayable AI/content texts the dashboard shows (same sources as dashboard.page)."""
    out: set[str] = set()
    lage = read_json(store.system("lage.json"), {}) or {}
    for k in ("courses", "exams", "warnings", "tasks", "hinweise", "kalender"):
        _walk(lage.get(k), out, k)
    _walk((read_json(store.system("projekte.json"), {}) or {}).get("projekte"), out, "projekte")
    _walk(read_json(store.student("feedback.json"), {}) or {}, out, "feedback")
    return out


def targets(store: Store) -> tuple[str, list[str]]:
    s = read_json(store.system("settings.json"), {}) or {}
    main = s.get("language", "en")
    return main, [l for l in (s.get("sprachen") or []) if l and l != main]


def load(store: Store, lang: str) -> dict:
    return read_json(store.system(f"inhalt_{lang}.json"), {}) or {}


def run(store: Store, log=print, max_chunks: int = 12) -> dict:
    """Translate new texts into all extra UI languages. Safe to call every run (no-op when nothing is new)."""
    from . import ki
    main, langs = targets(store)
    rep = {"sprachen": langs, "neu": 0, "fehler": None}
    if not langs:
        return rep
    texts = collect(store)
    for lang in langs:
        path = store.system(f"inhalt_{lang}.json")
        m = {k: v for k, v in load(store, lang).items() if k in texts}      # drop texts no longer shown
        todo = sorted(t for t in texts if t not in m)
        for i in range(0, min(len(todo), CHUNK * max_chunks), CHUNK):
            chunk = todo[i:i + CHUNK]
            prompt = (
                f"Translate every text in this JSON list into {ki.LANG_NAME.get(lang, lang)} (language code {lang}). "
                f"They are short texts of a student app (course rules, project steps, exam formats). "
                f"Return {{\"t\": [...]}} with exactly {len(chunk)} strings in the same order. Rules: keep names of people, "
                f"courses, tools and files, quotes inside „…“ or \"…\", numbers, dates, %, abbreviations (MC, APA, WS1, TA) and "
                f"separators like ' · ' unchanged. If a text is already in the target language, return it unchanged. "
                f"Natural, short app language – no explanations.\n\n" + json.dumps(chunk, ensure_ascii=False))
            try:
                out, _ = ki.call_claude(prompt, SCHEMA, store.root, model="sonnet", tools="", timeout=600)
            except ki.KIError as e:
                rep["fehler"] = f"{e.kind}: {e.msg}"[:200]
                log(f"  Übersetzung {lang}: {rep['fehler']}")
                break
            arr = out.get("t") if isinstance(out, dict) else None
            if not (isinstance(arr, list) and len(arr) == len(chunk) and all(isinstance(x, str) and x.strip() for x in arr)):
                rep["fehler"] = f"{lang}: falsche Form ({len(arr) if isinstance(arr, list) else '–'} statt {len(chunk)})"
                log(f"  Übersetzung {rep['fehler']}")
                continue
            m.update(zip(chunk, arr))
            rep["neu"] += len(chunk)
            write_json(path, m)                       # after every chunk: an interrupted run keeps its work
        write_json(path, m)
    return rep
