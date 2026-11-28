"""The SyllaAI/ folder ("filing cabinet", architecture Baustein 4).

Every piece of information has exactly one place. Human-readable = Markdown with
a fixed front matter (rule 6); raw data only in _system/.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from datetime import datetime, date
from pathlib import Path
from typing import Any

TREE = [
    "1_canvas",
    "2_hochschule",
    "3_kurse",
    "4_student",
    "briefings",
    "archiv",
    "_system/raw",
]

INDEX_TEXT = {
    "de": """# Mr. Mackey – Index

Wo liegt was (wird von der Software gepflegt).

| Ordner | Inhalt |
|---|---|
| `1_canvas/` | Schicht 1 – Aufbau von Canvas (mitgeliefert) |
| `2_hochschule/<Hochschule>/` | Schicht 2 – Hochschulprofil, Student Guide |
| `3_kurse/<Kurs>/` | Schicht 3 – Kursprofil, Syllabus, Dateien (Volltext), Ankündigungen, Aufgaben |
| `4_student/` | Schicht 4 – dein Profil, Ableitungen |
| `briefings/` | Briefings (JJJJ-MM-TT.md) |
| `archiv/` | beendete Kurse, aussortierte Ankündigungen |
| `_system/` | Rohdaten, Fingerabdrücke, letzter Lauf |
""",
    "en": """# Mr. Mackey – Index

Where everything is (maintained by the software).

| Folder | Content |
|---|---|
| `1_canvas/` | Layer 1 – how Canvas is structured (shipped) |
| `2_hochschule/<University>/` | Layer 2 – university profile, student guide |
| `3_kurse/<Course>/` | Layer 3 – course profile, syllabus, files (full text), announcements, assignments |
| `4_student/` | Layer 4 – your profile, derived figures |
| `briefings/` | briefings (YYYY-MM-DD.md) |
| `archiv/` | finished courses, filtered announcements |
| `_system/` | raw data, fingerprints, last run |
""",
}


def academic_year(today: date | None = None) -> tuple[str, str]:
    """(start, end) of the current academic year: 1 Aug – 31 Aug next year (covers summer retakes)."""
    t = today or date.today()
    y = t.year if t.month >= 8 else t.year - 1
    return f"{y}-08-01", f"{y + 1}-08-31"


def safe_name(name: str, maxlen: int = 80) -> str:
    """Readable, filesystem-safe name (Windows + macOS + iCloud)."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:maxlen] or "unnamed"


def _yaml_value(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_yaml_value(x) for x in v) + "]"
    s = str(v).replace('"', '\\"')
    return f'"{s}"'


def atomic_write(path: Path, text: str) -> None:
    """Write to a temp file in the same folder, then replace. A crash or a sync client
    (iCloud/OneDrive) never sees a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # unchanged content -> do not touch the file: every replace is a delete+create for iCloud, and conflict copies
    # ("lage 2.json", original gone) appeared when the PC wrote while the Mac app had the files open (22.11.)
    try:
        if path.is_file() and path.stat().st_size == len(text.encode("utf-8")) and path.read_text(encoding="utf-8") == text:
            return
    except (OSError, UnicodeDecodeError):
        pass
    fd, tmp = tempfile.mkstemp(prefix=".~", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        for i in range(6):   # Windows: target can be locked for a moment by a sync client / scanner
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == 5:
                    raise
                time.sleep(0.3 * (i + 1))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def write_md(path: Path, meta: dict, body: str) -> Path:
    fm = "\n".join(f"{k}: {_yaml_value(v)}" for k, v in meta.items())
    atomic_write(path, f"---\n{fm}\n---\n{body.rstrip()}\n")
    return path


def write_json(path: Path, data: Any) -> Path:
    atomic_write(path, json.dumps(data, indent=1, ensure_ascii=False))
    return path


def read_json(path: Path, default: Any = None) -> Any:
    """A damaged file (sync client wrote half, disk full …) never crashes the program: the damaged copy is kept
    next to it as <name>.kaputt-<time> and the default is returned (the next run rebuilds derived data)."""
    path = Path(path)
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError):
        try:
            path.replace(path.with_name(f"{path.name}.kaputt-{datetime.now():%Y%m%d-%H%M%S}"))
        except OSError:
            pass
        return default


# ---- cloud sync conflicts ------------------------------------------------------------------------------------------
# iCloud renames a file it considers conflicting to "name 2.json" – sometimes the original name then disappears.
# The program heals that before every run and on start: missing original -> copy takes its place; both present ->
# user data (✓/✕, learning progress) is merged entry by entry, everything else: newer wins. Losers go to _system/_konflikte.
_CONFLICT = re.compile(r"^(?P<stem>.+) (?P<n>[2-9])(?P<ext>\.jsonl?|\.md)$")
# .md only for files the program writes itself – course files are named like "Sessions 1 & 2.md" (real names!)
_OWN_MD = {"00_INDEX.md", "CLAUDE.md", "ableitungen.md", "aufgaben.md", "kursprofil.md", "kurzfassungen.md",
           "lernprofil.md", "profil.md", "syllabus.md", "uebersicht.md"}


def _is_conflict(p: Path) -> bool:
    m = _CONFLICT.match(p.name)
    if not m or "_konflikte" in p.parts:
        return False
    return m["ext"] != ".md" or (m["stem"] + ".md") in _OWN_MD


def _merge_entries(a: dict, b: dict, stamp_keys=("zeit", "zuletzt")) -> dict:
    """dict of dicts: per key the entry with the later time stamp wins."""
    out = dict(a)
    for k, v in b.items():
        if k not in out:
            out[k] = v
            continue
        ta = next((str(out[k].get(s)) for s in stamp_keys if isinstance(out[k], dict) and out[k].get(s)), "")
        tb = next((str(v.get(s)) for s in stamp_keys if isinstance(v, dict) and v.get(s)), "")
        if tb > ta:
            out[k] = v
    return out


def heal_conflicts(root: Path) -> list[str]:
    root = Path(root)
    done: list[str] = []
    cands = [p for p in root.rglob("* [2-9].*") if p.is_file() and _is_conflict(p)]
    if not cands:
        return done
    trash = root / "_system" / "_konflikte"
    for c in sorted(cands):
        m = _CONFLICT.match(c.name)
        orig = c.with_name(m["stem"] + m["ext"])
        try:
            if not orig.exists():
                c.replace(orig)
                done.append(f"{orig.relative_to(root)}: aus Konfliktkopie wiederhergestellt")
                continue
            loser = c
            if orig.name in ("erledigt.json", "lernfortschritt.json"):
                a, b = read_json(orig, {}) or {}, read_json(c, {}) or {}
                if orig.name == "erledigt.json":
                    merged = _merge_entries(a, b)
                else:
                    merged = dict(a)
                    merged["karten"] = _merge_entries(a.get("karten") or {}, b.get("karten") or {})
                    merged["verlauf"] = sorted({json.dumps(x, sort_keys=True): x for x in (a.get("verlauf") or []) + (b.get("verlauf") or [])}.values(),
                                               key=lambda x: str(x.get("datum") or x.get("zeit") or "") if isinstance(x, dict) else "")
                write_json(orig, merged)
                done.append(f"{orig.relative_to(root)}: zwei Stände zusammengeführt")
            elif c.stat().st_mtime > orig.stat().st_mtime:
                trash.mkdir(parents=True, exist_ok=True)
                orig.replace(trash / f"{orig.parent.name}_{orig.stem}.{datetime.now():%Y%m%d-%H%M%S}{orig.suffix}")
                c.replace(orig)
                done.append(f"{orig.relative_to(root)}: neuere Konfliktkopie übernommen")
                continue
            else:
                done.append(f"{orig.relative_to(root)}: ältere Konfliktkopie weggelegt")
            trash.mkdir(parents=True, exist_ok=True)
            loser.replace(trash / f"{loser.parent.name}_{loser.stem}.{datetime.now():%Y%m%d-%H%M%S}{loser.suffix}")
        except OSError as e:
            done.append(f"{c.name}: {e}")
    return done


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)

    def init(self, language: str = "en") -> list[Path]:
        made = []
        for d in TREE:
            p = self.root / d
            if not p.exists():
                p.mkdir(parents=True, exist_ok=True)
                made.append(p)
        idx = self.root / "00_INDEX.md"
        if not idx.exists():
            idx.write_text(INDEX_TEXT.get(language, INDEX_TEXT["en"]), encoding="utf-8")
            made.append(idx)
        return made

    # paths
    def system(self, *parts: str) -> Path:
        return self.root.joinpath("_system", *parts)

    def raw(self, *parts: str) -> Path:
        return self.root.joinpath("_system", "raw", *parts)

    def rel(self, p: Path) -> str:
        """Path inside the data folder, stored relative + with '/' so the same state works on
        Windows and macOS (several devices share one cloud folder)."""
        return Path(p).relative_to(self.root).as_posix()

    def resolve(self, d: str) -> Path:
        """Inverse of rel(); also repairs absolute paths written by older versions / other devices."""
        foreign_abs = d.startswith(("/", "\\")) or (len(d) > 1 and d[1] == ":")   # absolute on ANY OS (Mac path on Windows too)
        if not foreign_abs:
            return self.root / Path(d)
        p = Path(d)
        try:
            return self.root / p.relative_to(self.root)
        except ValueError:
            parts = d.replace("\\", "/").split("/")
            for anchor in ("3_kurse", "2_hochschule"):
                if anchor in parts:
                    return self.root.joinpath(*parts[parts.index(anchor):])
            return p

    def course_dir(self, course_name: str) -> Path:
        return self.root / "3_kurse" / safe_name(course_name)

    def uni_dir(self, uni: str) -> Path:
        return self.root / "2_hochschule" / safe_name(uni)

    def student(self, *parts: str) -> Path:
        return self.root.joinpath("4_student", *parts)

    # state
    def state(self) -> dict:
        return read_json(self.system("state.json"), {}) or {}

    def save_state(self, st: dict) -> None:
        write_json(self.system("state.json"), st)
