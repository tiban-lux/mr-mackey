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
from datetime import datetime, date, timedelta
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
# iCloud renames a file it considers conflicting to "name 2.json" (Mac) or "name(1).json" / "name 6(1).json" (Windows)
# – sometimes the original name then disappears. The writer device heals that before every run and while the app is
# open: missing original -> copy takes its place; both present -> merged (nothing that is only in one version is lost)
# or newer wins; the other version goes to _system/_konflikte. If copies pile up (sync client stuck, 12./13.12.2026)
# nothing is renamed and nothing is written until it is quiet again (sturm()) – renaming would only feed the jam.
_CONFLICT = re.compile(r"^(?P<stem>.+?)(?: (?P<n>[2-9]|[1-9]\d+))?(?:\((?P<w>\d+)\))?(?P<ext>\.jsonl?|\.md)$")
# .md only for files the program writes itself – course files are named like "Sessions 1 & 2.md" or
# "CEO Talks Posters (4).md" (real names!)
_OWN_MD = {"00_INDEX.md", "CLAUDE.md", "ableitungen.md", "aufgaben.md", "kursprofil.md", "kurzfassungen.md",
           "lernprofil.md", "profil.md", "syllabus.md", "uebersicht.md"}
# the user's own content: merged, never "newer wins" only; kept longer in _konflikte
USER_FILES = {"erledigt.json", "lernfortschritt.json", "anwesenheit.json", "handlungen.json", "eigene_dateien.json",
              "kursregeln.json", "feedback.json", "lernprofil.md", "ableitungen.md", "profil.md"}
_MERGE_JSON = USER_FILES | {"ki_state.json"}       # ki_state: losing entries would make the AI redo finished work
STURM_OFFEN = 20          # open copies at once …
STURM_6H = 30             # … or copies within 6 hours -> sync jam
STURM_RUHE_H = 2          # released after this many hours without a new copy
WARN_TAG = 5              # more than this per day -> warning in dashboard + briefing
AUFBEWAHREN = {"maschine": (14, 5), "nutzer": (90, 10)}    # days, and newest N per file that always stay


def conflict_original(p: Path) -> Path | None:
    """Original path of a sync conflict copy, None if p is not one."""
    p = Path(p)
    m = _CONFLICT.match(p.name)
    if not m or not (m["n"] or m["w"]) or "_konflikte" in p.parts:
        return None
    if m["ext"] == ".md" and (m["stem"] + ".md") not in _OWN_MD:
        return None
    return p.with_name(m["stem"] + m["ext"])


def _is_conflict(p: Path) -> bool:
    return conflict_original(p) is not None


def offene_kopien(root: Path) -> list[Path]:
    root = Path(root)
    out = []
    for p in root.rglob("*"):
        try:
            if _is_conflict(p) and p.is_file():
                out.append(p)
        except OSError:
            pass
    return sorted(out)


_TRASH_TS = re.compile(r"\.(\d{8}-\d{6})(?:-\d+)?(\.[^.]+)$")


def _trash_zeit(name: str) -> datetime | None:
    m = _TRASH_TS.search(name)
    try:
        return datetime.strptime(m[1], "%Y%m%d-%H%M%S") if m else None
    except ValueError:
        return None


def _trash_name(name: str) -> str:
    """'_system_lage.20261213-120549.json' -> '_system_lage.json' (groups the versions of one file)."""
    return _TRASH_TS.sub(r"\2", name)


def konflikte_seit(root: Path, seit: datetime) -> int:
    """Conflict copies since `seit`: the ones already put away (time in the name) + the ones still open."""
    root = Path(root)
    n = 0
    trash = root / "_system" / "_konflikte"
    if trash.is_dir():
        for p in trash.iterdir():
            t = _trash_zeit(p.name)
            if t and t >= seit:
                n += 1
    for p in offene_kopien(root):
        try:
            if datetime.fromtimestamp(p.stat().st_mtime) >= seit:
                n += 1
        except OSError:
            pass
    return n


def konflikte_heute(root: Path, now: datetime | None = None) -> int:
    now = now or datetime.now()
    return konflikte_seit(root, now.replace(hour=0, minute=0, second=0, microsecond=0))


def sturm(root: Path, now: datetime | None = None) -> dict | None:
    """Sync jam? -> {"offen", "6h", "juengste"} else None. Released by itself after STURM_RUHE_H quiet hours
    (the open copies stay until then – nothing is lost – and are healed in one go afterwards)."""
    now = now or datetime.now()
    offen = offene_kopien(root)
    if not offen:
        return None
    try:
        juengste = max(datetime.fromtimestamp(p.stat().st_mtime) for p in offen)
    except (OSError, ValueError):
        return None
    if now - juengste >= timedelta(hours=STURM_RUHE_H):
        return None
    n6 = konflikte_seit(root, now - timedelta(hours=6))
    if len(offen) > STURM_OFFEN or n6 > STURM_6H:
        return {"offen": len(offen), "6h": n6, "juengste": juengste.isoformat(timespec="minutes")}
    return None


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


def merge_newer_wins(older, newer):
    """Union of two versions: the newer value wins where both have one, but nothing that is only in one
    version gets lost (dicts merged recursively, lists/values: newer)."""
    if isinstance(older, dict) and isinstance(newer, dict):
        out = dict(older)
        for k, v in newer.items():
            out[k] = merge_newer_wins(older[k], v) if k in older else v
        return out
    return newer


def merge_json(name: str, older, newer):
    """Merge two versions of one of the program's JSON files (older/newer by file time)."""
    older = older if older is not None else {}
    newer = newer if newer is not None else {}
    if name == "erledigt.json" and isinstance(older, dict) and isinstance(newer, dict):
        return _merge_entries(older, newer)
    if name == "lernfortschritt.json" and isinstance(older, dict) and isinstance(newer, dict):
        merged = merge_newer_wins(older, newer)
        merged["karten"] = _merge_entries(older.get("karten") or {}, newer.get("karten") or {})
        merged["verlauf"] = sorted({json.dumps(x, sort_keys=True): x for x in (older.get("verlauf") or []) + (newer.get("verlauf") or [])}.values(),
                                   key=lambda x: str(x.get("datum") or x.get("zeit") or "") if isinstance(x, dict) else "")
        return merged
    if name == "ki_state.json" and isinstance(older, dict) and isinstance(newer, dict):
        return _merge_entries(older, newer)
    return merge_newer_wins(older, newer)


def _wegLegen(p: Path, trash: Path) -> Path:
    trash.mkdir(parents=True, exist_ok=True)
    orig = conflict_original(p) or p
    base = f"{orig.parent.name}_{p.stem}.{datetime.now():%Y%m%d-%H%M%S}"
    ziel = trash / f"{base}{p.suffix}"
    i = 2
    while ziel.exists():
        ziel = trash / f"{base}-{i}{p.suffix}"
        i += 1
    p.replace(ziel)
    return ziel


def aufbewahren(root: Path, now: datetime | None = None) -> int:
    """Retention for _system/_konflikte: machine files 14 days and at most the newest 5 per file; the user's own
    content 90 days and the newest 10 per file always stay. Returns the number of deleted copies."""
    now = now or datetime.now()
    trash = Path(root) / "_system" / "_konflikte"
    if not trash.is_dir():
        return 0
    gruppen: dict[str, list[tuple[datetime, Path]]] = {}
    for p in trash.iterdir():
        t = _trash_zeit(p.name)
        if p.is_file() and t:
            key = _trash_name(p.name)
            m = _CONFLICT.match(key)
            if m and (m["n"] or m["w"]):
                key = m["stem"] + m["ext"]
            gruppen.setdefault(key, []).append((t, p))
    weg = 0
    for name, versionen in gruppen.items():
        nutzer = any(name.endswith("_" + u) for u in USER_FILES)
        tage, min_n = AUFBEWAHREN["nutzer" if nutzer else "maschine"]
        versionen.sort(key=lambda x: x[0], reverse=True)
        for i, (t, p) in enumerate(versionen):
            jung = now - t <= timedelta(days=tage)
            behalten = (i < min_n or jung) if nutzer else (i < min_n and jung)
            if behalten:
                continue
            try:
                p.unlink()
                weg += 1
            except OSError:
                pass
    return weg


def heal_conflicts(root: Path, now: datetime | None = None) -> list[str]:
    root = Path(root)
    done: list[str] = []
    cands = offene_kopien(root)
    if not cands:
        try:
            n = aufbewahren(root, now)
            if n:
                done.append(f"_konflikte: {n} alte Kopien gelöscht (Aufbewahrungsregel)")
        except OSError:
            pass
        return done
    st = sturm(root, now)
    if st:
        return [f"Sync-Stau: {st['offen']} offene Kopien, {st['6h']} in 6 Stunden – nichts umbenannt, "
                f"Freigabe {STURM_RUHE_H} Stunden nach der letzten neuen Kopie"]
    trash = root / "_system" / "_konflikte"
    for c in cands:
        orig = conflict_original(c)
        try:
            if not c.exists():
                continue
            if not orig.exists():
                c.replace(orig)
                done.append(f"{orig.relative_to(root)}: aus Konfliktkopie wiederhergestellt")
                continue
            c_neuer = c.stat().st_mtime > orig.stat().st_mtime
            if orig.suffix == ".json" and orig.name in _MERGE_JSON:
                a, b = read_json(orig, None), read_json(c, None)
                merged = merge_json(orig.name, a if c_neuer else b, b if c_neuer else a)   # (older, newer)
                write_json(orig, merged)
                done.append(f"{orig.relative_to(root)}: zwei Stände zusammengeführt")
                _wegLegen(c, trash)
            elif c_neuer:
                _wegLegen(orig, trash)
                c.replace(orig)
                done.append(f"{orig.relative_to(root)}: neuere Konfliktkopie übernommen")
            else:
                _wegLegen(c, trash)
                done.append(f"{orig.relative_to(root)}: ältere Konfliktkopie weggelegt")
        except OSError as e:
            done.append(f"{c.name}: {e}")
    try:
        n = aufbewahren(root, now)
        if n:
            done.append(f"_konflikte: {n} alte Kopien gelöscht (Aufbewahrungsregel)")
    except OSError:
        pass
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
