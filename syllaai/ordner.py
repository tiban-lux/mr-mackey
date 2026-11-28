"""The student's OWN files (slides they built, Word docs, quizzes, Obsidian vaults …) – next to the Canvas data.

- Root folder of the own uni files: per device (device config `extra.eigene_ordner`, paths differ Mac/Windows).
- Mapping course -> folder, project -> folders: 4_student/ordner.json, RELATIVE to the root (same on all devices).
- New courses are mapped automatically (most similar folder name, else a folder is created) – no work for the student.
- Each run lists the files (read-only: name, type, changed) -> _system/eigene_dateien.json for dashboard + Claude.
Nothing is ever moved, changed or uploaded here.
"""
from __future__ import annotations

import difflib
import re
from datetime import datetime
from pathlib import Path

from .storage import Store, read_json, safe_name, write_json

IGNORE_DIRS = {".obsidian", ".git", "__pycache__", "node_modules", ".trash", "_Archiv (Canvas-Kopien)", "_Privat"}
SHOW_EXT = {".pptx", ".ppt", ".key", ".docx", ".doc", ".pages", ".pdf", ".xlsx", ".xls", ".numbers", ".md", ".canvas",
            ".html", ".txt", ".csv", ".png", ".jpg", ".jpeg", ".mp4", ".mov"}   # documents only, no program code
PROJECT_HINT = re.compile(r"proj|team|group|gruppe|present|pitch|story|brochure|venture|abgabe|build|canvas", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower().replace("&", " and ")).strip()


def root(cfg) -> Path | None:
    r = (getattr(cfg, "extra", None) or {}).get("eigene_ordner")
    return Path(r).expanduser() if r else None


def mapping(store: Store) -> dict:
    m = read_json(store.student("ordner.json"), {}) or {}
    m.setdefault("kurse", {})
    m.setdefault("projekte", {})
    return m


def auto_map(store: Store, base: Path, log=print) -> dict:
    """Map every course without a folder: best name match among the root's subfolders, else create one."""
    m = mapping(store)
    st = store.state()
    subs = [d.name for d in base.iterdir() if d.is_dir() and d.name not in IGNORE_DIRS and not d.name.startswith(".")] if base.is_dir() else []
    changed = False
    for cid, c in (st.get("courses") or {}).items():
        if c.get("info") or cid in m["kurse"]:
            continue
        name = c["name"]
        best, score = None, 0.0
        for s in subs:
            a, b = _norm(name), _norm(s)
            r = difflib.SequenceMatcher(None, a, b).ratio()
            if a.split()[0] == b.split()[0] if a and b else False:      # same first word ("Micro", "Management")
                r = max(r, 0.75)
            if r > score:
                best, score = s, r
        if best and score >= 0.6:
            m["kurse"][cid] = best
        else:
            new = safe_name(name, 60)
            (base / new).mkdir(parents=True, exist_ok=True)
            m["kurse"][cid] = new
            log(f"  Ordner angelegt: {new}")
        changed = True
    if changed:
        write_json(store.student("ordner.json"), m)
    return m


def scan(store: Store, base: Path, max_files: int = 400) -> dict:
    """List own files per course and project (read-only)."""
    m = mapping(store)
    out = {"stand": datetime.now().isoformat(timespec="seconds"), "kurse": {}, "projekte": {}}

    def files_in(rel: str, limit: int) -> list[dict]:
        d = base / rel
        res = []
        if not d.exists():
            return res
        for p in d.rglob("*"):
            if any(x in IGNORE_DIRS or x.startswith(".") for x in p.relative_to(base).parts):
                continue
            if p.is_file() and p.suffix.lower() in SHOW_EXT:
                try:
                    stt = p.stat()
                except OSError:
                    continue
                res.append({"pfad": p.relative_to(base).as_posix(), "typ": p.suffix.lower().lstrip("."),
                            "geaendert": datetime.fromtimestamp(stt.st_mtime).isoformat(timespec="minutes"), "kb": stt.st_size // 1024})
        res.sort(key=lambda x: x["geaendert"], reverse=True)
        return res[:limit]

    for cid, rel in m["kurse"].items():
        fl = files_in(rel, max_files)
        out["kurse"][cid] = {"ordner": rel, "anzahl": len(fl), "neueste": fl[:12],
                             "unterordner": sorted(d.name for d in (base / rel).iterdir() if d.is_dir() and not d.name.startswith(".") and d.name not in IGNORE_DIRS) if (base / rel).is_dir() else []}
    for pid, rels in m["projekte"].items():
        fl = [f for r in rels for f in files_in(r, max_files)]
        fl.sort(key=lambda x: x["geaendert"], reverse=True)
        out["projekte"][pid] = {"ordner": rels, "anzahl": len(fl), "neueste": fl[:10]}
    write_json(store.system("eigene_dateien.json"), out)
    return out


def run(store: Store, cfg, log=print) -> dict | None:
    base = root(cfg)
    if not base or not base.is_dir():
        return None
    auto_map(store, base, log)
    return scan(store, base)


def safe_path(cfg, rel: str) -> Path | None:
    """Absolute path of an own file – only inside the root (used by the local app to open a file)."""
    base = root(cfg)
    if not base:
        return None
    p = (base / rel).resolve()
    try:
        p.relative_to(base.resolve())
    except ValueError:
        return None
    return p if p.exists() else None
