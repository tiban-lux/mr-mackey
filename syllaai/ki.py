"""KI-Pipeline – the "head" of SyllaAI ("Bring your own AI": the user's own Claude Code subscription).

The software (body) fetches and stores; whatever has to be *understood* becomes a KI-Aufgabe:
    kalender      university calendar (holidays, exam weeks)         -> 2_hochschule/<Uni>/kalender.json
    kursregeln    syllabus -> weights, pass rules, attendance, exams -> _system/kursregeln.json
    handlungen    assignment text -> one concrete action per task    -> _system/handlungen.json
    lernquellen   which course files are lecture material            -> 3_kurse/<K>/lernen/quellen.json
    kapitel       one lecture file -> summary + cards (2 languages)  -> 3_kurse/<K>/lernen/kapitel/<id>.json
    projekte      group projects -> requirements + steps             -> _system/projekte.json

Design rules (bullet-proof):
- Each task has a fingerprint of its inputs. Unchanged input + valid output = never asked again.
- Output is forced through a JSON schema (claude --json-schema) AND checked again in Python.
  Invalid output never overwrites good data; the old file stays.
- Existing data without a fingerprint (made by hand earlier) is *adopted*, not overwritten.
- Everything is logged (_system/ki_log.jsonl); failures are visible in the dashboard and retried next run.
- Claude only gets read tools (Read, Glob, Grep) inside the data folder – it cannot change files itself.
- Errors are classified: not installed / not logged in / usage limit / timeout / invalid answer.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from .storage import Store, read_json, safe_name, write_json, write_md

PROMPT_VERSION = "2026-11-22.1"     # bump -> every task is redone once
DEFAULT_MODEL = "sonnet"            # extraction quality is high, uses far less of the user's limits than opus
TIMEOUT_S = 900
RETRIES = 1                         # one retry with the validation error fed back

LANG_NAME = {"de": "Deutsch", "en": "English", "fr": "Français", "es": "Español", "it": "Italiano", "pt": "Português",
             "nl": "Nederlands", "pl": "Polski", "lb": "Lëtzebuergesch", "ru": "Русский", "uk": "Українська",
             "tr": "Türkçe", "ar": "العربية", "zh": "中文"}

SYSTEM = """Du bist der Lese-Baustein der Software SyllaAI (persönlicher Studienassistent).
Du bekommst eine klar umrissene Aufgabe und antwortest AUSSCHLIESSLICH über das vorgegebene JSON-Schema.
Regeln (verbindlich):
1. Nur was in den Quellen steht. Fehlt etwas: null bzw. leere Liste – niemals raten oder aus Allgemeinwissen ergänzen.
2. Wortlaut-Felder enthalten das Original-Zitat (Originalsprache), alles andere kurz und klar formuliert.
3. Daten im Format JJJJ-MM-TT. Ein Datum ohne Jahr nur übernehmen, wenn das Jahr aus dem Kontext eindeutig ist.
4. Neuer schlägt älter: widersprechen sich Quellen, gilt die neuere; Kursangaben schlagen allgemeine Hochschulangaben.
5. Lies NUR die genannten Dateien (Pfade relativ zum aktuellen Ordner), keine Suche im ganzen Ordner – er enthält
   sehr viele Rohdaten. Große Dateien abschnittsweise (Read mit offset/limit, höchstens 500 Zeilen pro Aufruf). Du änderst nichts.
6. Keine Namen anderer Studierender in Ausgaben, außer es ist ausdrücklich verlangt (z. B. Team eines Gruppenprojekts)."""


class KIError(RuntimeError):
    def __init__(self, kind: str, msg: str):
        super().__init__(f"{kind}: {msg}")
        self.kind, self.msg = kind, msg


# --------------------------------------------------------------------------- Claude Code runner

def find_claude() -> str | None:
    """Path to the Claude Code executable. Windows npm installs ship a .cmd shim – call the real
    claude.exe behind it (no cmd.exe quoting problems with long JSON arguments)."""
    def runnable(cand: str | None) -> str | None:
        if not cand or not Path(cand).exists():
            return None
        if os.name == "nt" and Path(cand).suffix.lower() in (".cmd", ".ps1", ""):
            # npm shims: .ps1 cannot be started by Python at all, .cmd breaks long arguments -> the real claude.exe
            exe = Path(cand).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
            if exe.exists():
                return str(exe)
            cmd = Path(cand).with_suffix(".cmd")
            return str(cmd) if cmd.exists() else None
        return cand

    for cand in (os.environ.get("SYLLAAI_CLAUDE"), shutil.which("claude"),
                 str(Path.home() / ".local/bin/claude.exe"), str(Path.home() / ".local/bin/claude"),
                 str(Path.home() / ".claude/local/claude"), "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
        r = runnable(cand)
        if r:
            return r
    return None


def call_claude(prompt: str, schema: dict, cwd: Path, model: str = DEFAULT_MODEL, timeout: int = TIMEOUT_S,
                tools: str = "Read", chrome: bool = False, add_dirs: list | None = None) -> tuple[dict, dict]:
    """One headless Claude Code call. Returns (structured_output, meta). Raises KIError."""
    exe = find_claude()
    if not exe:
        raise KIError("nicht_installiert", "Claude Code wurde nicht gefunden (Befehl 'claude').")
    cmd = [exe, "-p", "--output-format", "json", "--model", model,
           "--tools", tools or "", "--permission-mode", "dontAsk", "--no-session-persistence",
           # no MCP servers of the user's setup: measured 22.11. – 203k tokens base load with them, 2.8k without
           "--strict-mcp-config",
           *(["--chrome", "--allowedTools", "mcp__claude-in-chrome__*"] if chrome else []),
           *[x for d in (add_dirs or []) for x in ("--add-dir", str(d))],
           "--system-prompt", SYSTEM, "--json-schema", json.dumps(schema, ensure_ascii=False)]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=str(cwd), timeout=timeout)
    except subprocess.TimeoutExpired:
        raise KIError("timeout", f"keine Antwort nach {timeout} s")
    except OSError as e:
        raise KIError("nicht_installiert", str(e))
    out = (r.stdout or "").strip()
    try:
        data = json.loads(out[out.index("{"):]) if out else {}
    except ValueError:
        data = {}
    meta = {"sekunden": round(time.time() - t0, 1), "turns": data.get("num_turns"), "kosten_usd": data.get("total_cost_usd"),
            "modell": model}
    text = " ".join(str(x) for x in (data.get("result"), r.stderr, out[:300]) if x)
    low = text.lower()
    if not data or data.get("is_error") or data.get("subtype") not in (None, "success"):
        if any(k in low for k in ("login", "log in", "authenticat", "/login", "not logged", "credential", "oauth")):
            raise KIError("nicht_angemeldet", "Claude Code ist nicht angemeldet – einmal 'claude' starten und /login.")
        if any(k in low for k in ("usage limit", "limit reached", "5-hour", "weekly limit", "out of extra usage", "credit balance")):
            raise KIError("limit", "Nutzungslimit des Claude-Abos erreicht – wird beim nächsten Lauf fortgesetzt. " + text[:200])
        if data.get("api_error_status") in (429, 500, 502, 503, 529) or any(k in low for k in ("overloaded", "rate limit", "rate_limit", "timeout", "connection")):
            raise KIError("ueberlastet", "Dienst kurz überlastet: " + text[:300])
        if "prompt is too long" in low:
            raise KIError("zu_gross", "Eingabe zu groß für das Kontextfenster: " + text[:200])
        if "chrome" in low and any(k in low for k in ("not connected", "extension", "no browser", "not available", "nicht verbunden")):
            raise KIError("chrome", "Chrome mit der Claude-Erweiterung ist nicht verbunden (Chrome öffnen, Erweiterung angemeldet).")
        raise KIError("fehler", (text or f"Exit-Code {r.returncode}")[:400])
    so = data.get("structured_output")
    if so is None:
        try:
            so = json.loads(data.get("result") or "")
        except ValueError:
            raise KIError("ungueltig", "Antwort ohne strukturierte Ausgabe")
    return so, meta


# --------------------------------------------------------------------------- Chrome + daily budget

TAG_MINUTEN = 90         # AI working time per day (sum over all steps) – a small plan must not be eaten up by Mr. Mackey.
                         # Measured on one account with 7 courses: 5–56 min on normal days, about 2 h for the first reading.
LIMIT_PAUSE_MIN = 120    # after "usage limit reached": do not even try for this long
CHROME_WARTEN_S = 12     # the Claude extension needs a moment to connect after Chrome starts


def chrome_laeuft() -> bool:
    try:
        if sys.platform == "darwin":
            return subprocess.run(["pgrep", "-x", "Google Chrome"], capture_output=True, timeout=10).returncode == 0
        if os.name == "nt":
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq chrome.exe", "/NH"], capture_output=True, text=True, timeout=15)
            return "chrome.exe" in (r.stdout or "").lower()
        return subprocess.run(["pgrep", "-f", "chrome"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return True          # cannot tell -> do not start anything


def chrome_bereit(settings: dict | None = None, log=print, warten: float | None = None) -> bool:
    """Steps that read through Claude in Chrome (Roll Call, school mail, WhatsApp briefing) failed whenever Chrome was
    closed. Start it in the background (once, not in front of the user's work) and give the extension time to connect.
    Returns True when Chrome was started here. Switch off: settings "technik": {"chrome_selbst_oeffnen": false}."""
    tech = (settings or {}).get("technik") or {}
    if tech.get("chrome") is False or tech.get("chrome_selbst_oeffnen") is False or chrome_laeuft():
        return False
    try:
        if sys.platform == "darwin":
            subprocess.run(["open", "-g", "-a", "Google Chrome"], capture_output=True, timeout=20)
        elif os.name == "nt":
            exe = next((p for p in (Path(os.environ.get(v, "")) / "Google" / "Chrome" / "Application" / "chrome.exe"
                                    for v in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData") if os.environ.get(v)) if p.is_file()), None)
            if not exe:
                return False
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7                               # SW_SHOWMINNOACTIVE: minimised, the user's window keeps the focus
            subprocess.Popen([str(exe)], startupinfo=si, close_fds=True)
        else:
            return False
    except (OSError, subprocess.SubprocessError) as e:
        log(f"  Chrome konnte nicht geöffnet werden: {e!r}")
        return False
    log("  Chrome geöffnet (für Anwesenheit / Schulmail)")
    time.sleep(CHROME_WARTEN_S if warten is None else warten)
    return True


def verbrauch_heute(store: Store) -> float:
    """Seconds the AI worked today (sum over the steps in ki_log.jsonl)."""
    heute, s = _today().isoformat(), 0.0
    try:
        with open(store.system("ki_log.jsonl"), encoding="utf-8") as f:
            for line in f:
                if heute not in line[:60]:
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if str(e.get("zeit", "")).startswith(heute):
                    s += float(e.get("sekunden") or 0)
    except OSError:
        pass
    return s


# --------------------------------------------------------------------------- validation (independent of the CLI)

def validate(v: Any, s: dict, path: str = "$") -> list[str]:
    """Small JSON-schema subset validator: type, properties, required, items, enum, min/maxItems, additionalProperties."""
    errs: list[str] = []
    t = s.get("type")
    types = t if isinstance(t, list) else [t] if t else []
    pyt = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float), "boolean": bool, "null": type(None)}
    if types:
        ok = False
        for tt in types:
            if tt == "integer" and isinstance(v, bool):
                continue
            if tt in ("number", "integer") and isinstance(v, bool):
                continue
            if isinstance(v, pyt[tt]):
                ok = True
        if not ok:
            return [f"{path}: Typ {type(v).__name__} statt {types}"]
    if "enum" in s and v not in s["enum"]:
        errs.append(f"{path}: {v!r} nicht in {s['enum']}")
    if isinstance(v, dict):
        for k in s.get("required", []):
            if k not in v:
                errs.append(f"{path}: Feld '{k}' fehlt")
        props = s.get("properties", {})
        for k, val in v.items():
            if k in props:
                errs += validate(val, props[k], f"{path}.{k}")
            elif isinstance(s.get("additionalProperties"), dict):
                errs += validate(val, s["additionalProperties"], f"{path}.{k}")
    if isinstance(v, list):
        if "minItems" in s and len(v) < s["minItems"]:
            errs.append(f"{path}: weniger als {s['minItems']} Einträge")
        if "maxItems" in s and len(v) > s["maxItems"]:
            errs.append(f"{path}: mehr als {s['maxItems']} Einträge")
        if "items" in s:
            for i, x in enumerate(v):
                errs += validate(x, s["items"], f"{path}[{i}]")
    return errs[:20]


# --------------------------------------------------------------------------- schemas

S_STR = {"type": "string"}
S_STRN = {"type": ["string", "null"]}
S_DATE = {"type": ["string", "null"], "description": "JJJJ-MM-TT oder null"}
S_PAIR = {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2,
          "description": "[Kurssprache, Nutzersprache]"}

SCHEMA_KALENDER = {"type": "object", "required": ["zeitraeume", "quelle", "gilt_fuer"], "properties": {
    "gilt_fuer": S_STR, "quelle": S_STR,
    "zeitraeume": {"type": "array", "items": {"type": "object", "required": ["art", "von", "bis", "name"], "properties": {
        "art": {"type": "string", "enum": ["ferien", "pruefungen", "nachpruefungen", "unterricht_ende", "semester_start"]},
        "von": S_STR, "bis": S_STR, "name": S_STR}}}}}

SCHEMA_REGELN = {"type": "object", "required": ["gewichte_syllabus", "bestehensgrenzen", "anwesenheit", "pruefungen", "peer_review", "sonstiges", "quellen"],
                 "properties": {
    "gewichte_syllabus": {"type": ["object", "null"], "additionalProperties": {"type": "number"},
                          "description": "Notenbestandteil -> Prozent, laut Syllabus"},
    "bestehensgrenzen": {"type": ["object", "null"], "required": ["wortlaut", "gilt_fuer"],
                         "properties": {"wortlaut": S_STR, "gilt_fuer": S_STR}},
    "anwesenheit": {"type": ["object", "null"], "required": ["schwellen", "folge", "wortlaut"],
                    "properties": {"schwellen": S_STRN, "folge": S_STRN, "wortlaut": S_STRN}},
    "pruefungen": {"type": "array", "items": {"type": "object", "required": ["art", "datum", "format"], "properties": {
        "art": S_STR, "datum": S_DATE, "zeit": S_STRN, "format": S_STRN, "stoff": S_STRN}}},
    "peer_review": S_STRN,
    "sonstiges": {"type": "array", "items": S_STR, "maxItems": 8},
    "quellen": {"type": "array", "items": S_STR}}}

SCHEMA_HANDLUNGEN = {"type": "object", "required": ["handlungen"], "properties": {
    "handlungen": {"type": "array", "items": {"type": "object", "required": ["id", "text", "text_en"], "properties": {
        "id": {"type": "integer"}, "text": S_STR, "text_en": S_STR}}}}}

SCHEMA_QUELLEN = {"type": "object", "required": ["kurssprache", "quellen"], "properties": {
    "kurssprache": {"type": "string", "description": "ISO-Code der Unterrichtssprache, z. B. en"},
    "quellen": {"type": "array", "items": {"type": "object", "required": ["datei", "art", "titel", "nummer"], "properties": {
        "datei": S_STR, "art": {"type": "string", "enum": ["vorlesung", "lektuere", "uebung", "organisatorisch", "sonstiges"]},
        "titel": S_STR, "nummer": {"type": ["string", "null"], "description": "Kapitel-/Sitzungsnummer wie im Dateinamen, sonst null"}}}}}}

SCHEMA_KAPITEL = {"type": "object", "required": ["titel", "kurz", "karten"], "properties": {
    "titel": S_PAIR,
    "kurz": {"type": "array", "items": S_PAIR, "minItems": 3, "maxItems": 8},
    "karten": {"type": "array", "minItems": 4, "maxItems": 10, "items": {"type": "object", "required": ["t", "q", "a", "s"], "properties": {
        "t": {"type": "string", "enum": ["open", "mc", "tf"]},
        "q": S_PAIR, "a": S_PAIR,
        "o": {"type": "array", "items": S_PAIR, "minItems": 2, "maxItems": 5},
        "c": {"type": ["integer", "boolean"], "description": "mc: Index der richtigen Option (0-basiert); tf: true/false"},
        "s": {"type": ["integer", "null"], "description": "Folien-/Seitennummer als Beleg"}}}}}}

SCHEMA_PROJEKTE = {"type": "object", "required": ["projekte"], "properties": {
    "projekte": {"type": "array", "items": {"type": "object",
        "required": ["course_id", "task_id", "titel", "art", "frist", "anteil", "thema", "team", "anforderungen", "unbekannt", "schritte", "quelle", "termine"],
        "properties": {
            "course_id": {"type": "integer"}, "task_id": {"type": ["integer", "null"]}, "titel": S_STR, "art": S_STR,
            "frist": S_STR, "anteil": S_STR, "thema": S_STRN, "team": {"type": "array", "items": S_STR},
            "anforderungen": {"type": "array", "items": S_STR}, "unbekannt": {"type": "array", "items": S_STR},
            "quelle": S_STR,
            "termine": {"type": "array", "items": {"type": "object", "required": ["datum", "was"], "properties": {"datum": S_DATE, "was": S_STR}}},
            "schritte": {"type": "array", "minItems": 2, "maxItems": 20, "items": {"type": "object", "required": ["text"], "properties": {
                "text": S_STR, "frist": S_STRN}}}}}}}}


def _check_kapitel(o: dict) -> list[str]:
    errs = []
    for i, k in enumerate(o.get("karten", [])):
        if k["t"] == "mc":
            if not isinstance(k.get("o"), list) or not isinstance(k.get("c"), int) or isinstance(k.get("c"), bool) \
                    or not 0 <= k["c"] < len(k["o"]):
                errs.append(f"karten[{i}]: mc braucht o[] und gültigen Index c")
        if k["t"] == "tf" and not isinstance(k.get("c"), bool):
            errs.append(f"karten[{i}]: tf braucht c = true/false")
    return errs


def _check_dates(o: Any, path="$", keys=("datum", "von", "bis")) -> list[str]:
    errs = []
    if isinstance(o, dict):
        for k, v in o.items():
            if k in keys and isinstance(v, str):
                try:
                    date.fromisoformat(v)
                except ValueError:
                    errs.append(f"{path}.{k}: kein Datum JJJJ-MM-TT: {v!r}")
            else:
                errs += _check_dates(v, f"{path}.{k}", keys)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            errs += _check_dates(v, f"{path}[{i}]", keys)
    return errs


# --------------------------------------------------------------------------- tasks

@dataclass
class Task:
    key: str                     # unique + stable, e.g. "kursregeln:1196"
    titel: str                   # human readable
    prio: int                    # lower first
    fp_parts: list[str]
    prompt: str
    schema: dict
    apply: Callable[[dict], None]
    adopt: Callable[[], bool] = lambda: False      # existing output without fingerprint -> keep it
    extra_check: Callable[[dict], list[str]] = lambda o: []
    model: str = DEFAULT_MODEL
    tools: str = "Read"          # least privilege: only what the task needs
    chrome: bool = False         # needs the user's Chrome (Claude in Chrome) – run one at a time
    add_dirs: list = field(default_factory=list)   # extra read-only folders (the student's own files)
    fp: str = ""

    def __post_init__(self):
        h = hashlib.sha256(PROMPT_VERSION.encode())
        for p in self.fp_parts:
            h.update(b"\0" + p.encode("utf-8", "replace"))
        self.fp = h.hexdigest()[:20]


def fair_order(tasks: list) -> list:
    """Lower prio first; inside one prio the courses take turns (1st task of every course, then the 2nd of every
    course …). Before, all study chapters of the first course were done before the second course got one – when the time
    of a run was over, a new user saw study material for one course only."""
    seen: dict = {}
    ranked = []
    for i, t in enumerate(tasks):
        part = t.key.split(":")
        kurs = part[1] if len(part) > 1 and part[1].isdigit() else ""
        n = seen.get((t.prio, kurs), 0)
        seen[(t.prio, kurs)] = n + 1
        ranked.append((t.prio, n if kurs else 0, i, t))
    return [t for *_, t in sorted(ranked, key=lambda r: r[:3])]


def _txt(p: Path, limit: int = 0) -> str:
    try:
        t = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return t[:limit] if limit else t


def _ohne_stand(text: str) -> str:
    """A stored file without the line that only says when it was last written."""
    return re.sub(r"(?m)^stand: .*\n", "", text, count=1)


def _strip_html(s: str | None) -> str:
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s or "", flags=re.S | re.I)
    s = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    import html as _h
    s = _h.unescape(s)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()


def same_notice(a: dict, b: dict) -> bool:
    """Two notices about the same thing: same kind, same day, same course (or one without course) and mostly the same
    words – or literally the same entry."""
    if (a.get("quelle"), a.get("art"), a.get("text")) == (b.get("quelle"), b.get("art"), b.get("text")):
        return True
    if a.get("art") != b.get("art") or a.get("datum") != b.get("datum"):
        return False
    ca, cb = a.get("course_id"), b.get("course_id")
    if ca and cb and ca != cb:
        return False
    stop = {"der", "die", "das", "am", "im", "in", "und", "ist", "vom", "von", "für", "fuer", "heute", "the", "a", "of", "on", "is", "to", "and"}
    wa, wb = ({w for w in re.findall(r"[a-z0-9äöüß]+", (x.get("text") or "").lower()) if w not in stop} for x in (a, b))
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.6


def _slug(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:8]


def _today() -> date:
    return date.today()


KAL_NAME = re.compile(r"calend|academic|planning|year", re.I)
KAL_NAME2 = re.compile(r"kalender|calendrier|semester|holiday|vacances|ferien|term dates|key dates", re.I)
KAL_WORT = re.compile(r"holidays?|vacation|\bbreak\b|exam(ination)? (week|period|session)|resit|retake|semester|"
                      r"ferien|prüfungswoche|pruefungswoche|vorlesungsfrei|vacances|examens|congé|rentrée|rattrapage", re.I)
KAL_EIGEN = "kalender_eigen"        # folder inside 2_hochschule/<Uni>/: the user's own calendar file (any format)


def kalender_kandidaten(ud: Path) -> tuple[list[Path], list[Path]]:
    """Files that may hold the academic calendar: (extracted Canvas files, the user's own files).
    1. by file name (as before); 2. if no name fits: more names (other languages); 3. still nothing: by content
    (at least three different calendar words in the text) – a school may call the file anything.
    The user's own files (folder kalender_eigen) always count."""
    eigene = sorted(f for f in (ud / KAL_EIGEN).glob("*") if f.is_file() and not f.name.startswith((".", "LIESMICH", "README")))
    alle = [f for f in ud.rglob("dateien/*.md")]
    cand = [f for f in alle if KAL_NAME.search(f.name)] or [f for f in alle if KAL_NAME2.search(f.name)]
    if not cand:
        for f in alle:
            hits = {m.group(0).lower() for m in KAL_WORT.finditer(_txt(f, 8000))}
            if len(hits) >= 3:
                cand.append(f)
    return cand, eigene


GRUPPE = re.compile(r"group|gruppe|team|project|projekt|presentation|präsentation", re.I)


def syllabus_gruppenteile(regeln: dict, schon: set) -> dict:
    """{course_id: {graded part: percent}} – parts of the syllabus weights that are named like group or project work,
    for courses that are not in 'schon' (they already have a project or a candidate)."""
    out = {}
    for cid, r in (regeln or {}).items():
        if not isinstance(r, dict) or not str(cid).isdigit() or int(cid) in schon:
            continue
        w = r.get("gewichte_syllabus")
        hit = {k: v for k, v in w.items() if GRUPPE.search(str(k))} if isinstance(w, dict) else {}
        if hit:
            out[int(cid)] = hit
    return out


class Pipeline:
    def __init__(self, store: Store, settings: dict | None = None, log=print, canvas=None, erneut: str | None = None,
                 eigene_root: Path | None = None):
        self.eigene_root = Path(eigene_root) if eigene_root else None
        self.store, self.log, self.cv = store, log, canvas
        self.erneut = erneut          # key prefix: redo these tasks even if unchanged/adopted (user request)
        self.settings = settings or read_json(store.system("settings.json"), {}) or {}
        self.lang = self.settings.get("language", "en")
        self.st = store.state()
        self.state_path = store.system("ki_state.json")
        self.kstate = read_json(self.state_path, {}) or {}
        import threading
        self._lock = threading.Lock()

    # ---------- helpers
    def courses(self) -> list[tuple[int, dict, Path]]:
        out = []
        for cid, c in (self.st.get("courses") or {}).items():
            out.append((int(cid), c, self.store.resolve(c["dir"])))
        return out

    def raw(self, cid: int, name: str, default=None):
        return read_json(self.store.raw(str(cid), name), default)

    def uni_dir(self) -> Path | None:
        uni = ((self.settings.get("layer2") or {}).get("university"))
        if uni:
            return self.store.uni_dir(uni)
        d = sorted((self.store.root / "2_hochschule").glob("*"))
        return d[0] if d else None

    def _original(self, file_id: int) -> Path | None:
        """Download an original Canvas file once into _system/originale/ (only for tasks that need the layout)."""
        p = self.store.system("originale", f"{file_id}.pdf")
        if p.exists() and p.stat().st_size > 0:
            return p
        if not self.cv:
            return None
        try:
            import requests
            meta = self.cv.get(f"files/{file_id}")
            r = requests.get(meta["url"], headers=self.cv.s.headers, timeout=120)
            r.raise_for_status()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(r.content)
            return p
        except Exception as e:
            self.log(f"    Original {file_id} nicht ladbar: {e}")
            return None

    def _merge_json(self, path: Path, key: str, value: Any, info: str):
        with self._lock:
            data = read_json(path, {}) or {}
            data.setdefault("_info", info)
            data[key] = value
            write_json(path, data)

    # ---------- task builders
    def tasks(self) -> list[Task]:
        T: list[Task] = []
        T += self._t_kalender()
        for cid, c, base in self.courses():
            if c.get("info"):
                continue
            T += self._t_kursregeln(cid, c, base)
            T += self._t_handlungen(cid, c, base)
            T += self._t_lernquellen(cid, c, base)
            T += self._t_kapitel(cid, c, base)
        T += self._t_projekte()
        T += self._t_projektstand()
        T += self._t_anwesenheit()
        T += self._t_schulmail()
        T += self._t_hinweise()
        T += self._t_feedback()
        return fair_order(T)

    def _t_kalender(self) -> list[Task]:
        ud = self.uni_dir()
        if not ud:
            return []
        cand, eigene = kalender_kandidaten(ud)
        if not cand and not eigene:
            return []
        # newest first (file names start with the upload date) – old years are noise and cost context
        files = sorted(cand, key=lambda f: f.name, reverse=True)[:3]
        out_path = ud / "kalender.json"
        # calendars are tables: the extracted text mixes columns (e.g. Dec/Jan). Give Claude the original PDF.
        pdfs = []
        for f in files[:2]:
            m = re.search(r'^canvas_id:\s*(\d+)', _txt(f, 800), re.M)
            if m and re.search(r'^typ:\s*"?pdf', _txt(f, 800), re.M):
                p = self._original(int(m.group(1)))
                if p:
                    pdfs.append(p)
        listing = "\n".join(sorted(self.store.rel(f) for f in files))
        orig = "\n".join(self.store.rel(p) for p in pdfs)
        own = "\n".join(self.store.rel(f) for f in eigene)
        own_fp = [f"{f.name}:{f.stat().st_size}:{int(f.stat().st_mtime)}" for f in eigene]

        def apply(o):
            o.update({"schicht": 2, "hochschule": ud.name, "erstellt_von": f"Claude Code (KI-Pipeline {PROMPT_VERSION})",
                      "art": "abgeleitet", "erstellt": _today().isoformat()})
            write_json(out_path, o)
        return [Task("kalender", "Hochschulkalender (Ferien, Prüfungswochen)", 0, [listing] + [_txt(f) for f in files] + own_fp,
                     f"""Aufgabe: Finde den aktuell gültigen akademischen Kalender und gib Ferien, Prüfungswochen, Nachprüfungen,
letzten Unterrichtstag und Semesterstart zurück. Heute ist {_today().isoformat()}.
Kandidaten als Text: {listing}
Originale als PDF (BEVORZUGT lesen – Kalender sind Tabellen, im Text sind Spalten/Monate oft vermischt):
{orig or '(keine)'}
{('Vom Nutzer selbst hingelegt (GILT VOR ALLEM ANDEREN – das ist sein Kalender):' + chr(10) + own) if own else ''}
Prüfe jede Angabe gegen die Wochentage (z. B. 1-Jan = Friday passt zu 2027).
Wähle die Datei des Jahrgangs des Nutzers: Kohorten-Code „{self._cohort()}“ (aus den Kursnamen, z. B. „BIB3_…“) – das ist
der Name des Jahrgangs, NICHT das Studienjahr. Enthält ein Dateiname diesen Code, nimm diese Datei; sonst die neueste für das
akademische Jahr {self._academic_year()}.
Nur Zeiträume, die du sicher aus der Datei ablesen kannst. 'quelle' = Dateiname. 'gilt_fuer' = Jahrgang/Jahr laut Datei.""",
                     SCHEMA_KALENDER, apply, adopt=lambda: out_path.exists() and not eigene, extra_check=_check_dates)]

    def _t_kursregeln(self, cid, c, base) -> list[Task]:
        syl = base / "syllabus.md"
        extra = [f for f in (base / "dateien").glob("*.md") if re.search(r"syllab|course.?outline|course.?guide", f.name, re.I)]
        if not syl.exists() and not extra:
            return []
        path = self.store.system("kursregeln.json")
        files = "\n".join(self.store.rel(f) for f in ([syl] if syl.exists() else []) + extra)
        ev = self.raw(cid, "events.json", []) or []
        # local time: Canvas stores UTC ("13:30Z" is 14:30 in Luxembourg) – given raw, every exam time from the calendar
        # came out one hour early (two in summer)
        from .crawl import local
        sessions = [f"{local(e['start_at']).strftime('%Y-%m-%d %H:%M')}  {e.get('title', '')}" + (" (freiwillig)" if re.search(r"\bTA\b|optional", e.get("title", ""), re.I) else "")
                    for e in sorted((x for x in (ev if isinstance(ev, list) else []) if x.get("start_at")), key=lambda e: e["start_at"])]
        sess_txt = "\n".join(f"{i + 1:>2}. {s}" for i, s in enumerate(sessions)) or "(keine)"
        # the fingerprint leaves out the line "stand: <today>" of syllabus.md: with it every course was read again by the
        # AI once a day although nothing had changed (and each reading named exams a little differently)
        return [Task(f"kursregeln:{cid}", f"Kursregeln {c['name']}", 1, ["v3", files, sess_txt, _ohne_stand(_txt(syl))] + [_txt(f) for f in extra],
                     f"""Aufgabe: Lies die Kursregeln des Kurses „{c['name']}“ (Canvas-ID {cid}) aus diesen Dateien:
{files}
Gesucht:
- gewichte_syllabus: Notenbestandteile mit Prozent (genau wie im Syllabus benannt), sonst null
- bestehensgrenzen: Mindestanforderungen zum Bestehen (Wortlaut + wofür), sonst null
- anwesenheit: schwellen NUR kompakt als Prozentgrenzen (z. B. „15 % / 40 %“), folge = Konsequenz in einem Satz, wortlaut = Zitat – sonst null
- pruefungen: NUR Prüfungen (Midterm, Final, Exam #1/#2, Test, Quiz mit Note) – keine Paper Show, keine normalen Abgaben,
  keine Projekt-Präsentationen. AUSNAHME: Nennt der Syllabus eine Präsentation ausdrücklich als Final/Midterm/Exam
  (z. B. „Final Exam: group presentations“), IST sie eine Prüfung – dann art = „Final“ und format = „Gruppenpräsentation“. Je Prüfung Datum (JJJJ-MM-TT oder null), Zeit, Format, Stoff.
  Nennt der Syllabus nur eine Sitzungsnummer („Session 13“), ordne sie über die Kalendertermine unten zu (n-te Pflichtsitzung,
  freiwillige nicht mitzählen) und nur, wenn das eindeutig ist; dann in 'format' den Zusatz „(Datum aus Sitzung N abgeleitet)“. Liegt ein Datum in einem früheren Studienjahr (Syllabus vom Vorjahr), Datum = null.
  Akademisches Jahr: {self._academic_year()}.
Kalendertermine des Kurses (Canvas, chronologisch, Ortszeit):
{sess_txt}
- peer_review: Anteil/Regel, sonst null
- sonstiges: höchstens 8 wirklich praxisrelevante Regeln (Lektüre-Pflicht, Abgabe-Regeln, Kontaktweg …), kurz, auf {LANG_NAME.get(self.lang, self.lang)}
- quellen: welche Dateien du benutzt hast""",
                     SCHEMA_REGELN, lambda o: self._merge_json(path, str(cid), o, "KI-Schritt: Kursregeln aus dem Syllabus. Art: abgeleitet. Wortlaut = Original."),
                     adopt=lambda: str(cid) in (read_json(path, {}) or {}), extra_check=_check_dates)]

    def _cohort(self) -> str:
        l2 = self.settings.get("layer2") or {}
        return f"{l2.get('programme') or ''}{l2.get('year') or ''}".upper() or "unbekannt"

    def _academic_year(self) -> str:
        t = _today()
        y = t.year if t.month >= 8 else t.year - 1
        return f"{y}/{y + 1} (August {y} – Juli {y + 1})"

    def _open_assignments(self, cid) -> list[dict]:
        ag = self.raw(cid, "assignment_groups.json", []) or []
        out = []
        cutoff = (_today().toordinal() - 45)
        for g in ag if isinstance(ag, list) else []:
            for a in g.get("assignments", []):
                due = a.get("due_at")
                if due and date.fromisoformat(due[:10]).toordinal() < cutoff:
                    continue
                if "not_graded" in (a.get("submission_types") or []) and not a.get("description"):
                    continue
                out.append({"id": a["id"], "name": a.get("name"), "faellig": due, "abgabe": a.get("submission_types"),
                            "gruppe": g.get("name"), "beschreibung": _strip_html(a.get("description"))[:2500]})
        return out

    def _t_handlungen(self, cid, c, base) -> list[Task]:
        items = self._open_assignments(cid)
        if not items:
            return []
        path = self.store.system("handlungen.json")
        have = read_json(path, {}) or {}
        payload = json.dumps(items, ensure_ascii=False, indent=0)

        def apply(o):
            ids = {a["id"] for a in items}
            with self._lock:
                data = read_json(path, {}) or {}
                data.setdefault("_info", "KI-Schritt: konkrete Handlung pro Aufgabe aus der Aufgabenbeschreibung. Art: abgeleitet.")
                for h in o["handlungen"]:
                    if h["id"] in ids:
                        data[str(h["id"])] = {self.lang: h["text"], "en": h["text_en"]}
                write_json(path, data)
        return [Task(f"handlungen:{cid}", f"„Zu tun“ {c['name']}", 2, [payload],
                     f"""Aufgabe: Formuliere für jede Aufgabe des Kurses „{c['name']}“ die konkrete Handlung, die der Studierende tun muss –
ein kurzer Satz, Handlung vorne (z. B. „Podcast hören + kurzen Absatz schreiben: Welch oder Deming – und warum“).
Nicht den Canvas-Titel wiederholen, sondern sagen, WAS zu tun ist (Format, Umfang, Abgabeweg), nur aus der Beschreibung.
Fehlt die Beschreibung: „Aufgabe in Canvas ansehen (keine Beschreibung)“ + Abgabeart.
'text' auf {LANG_NAME.get(self.lang, self.lang)}, 'text_en' auf Englisch. Eine Zeile pro Aufgabe-ID, alle IDs.
Aufgaben (JSON):
{payload}""",
                     SCHEMA_HANDLUNGEN, apply,
                     adopt=lambda: all(str(a["id"]) in have for a in items),
                     extra_check=lambda o: [f"ID {i} fehlt" for i in {a["id"] for a in items} - {h["id"] for h in o["handlungen"]}])]

    def _t_lernquellen(self, cid, c, base) -> list[Task]:
        # order by lower-case name: Windows sorts paths without case, macOS with – the same folder gave two different
        # fingerprints, and a Mac and a PC of the same user redid this task in turns
        files = sorted((base / "dateien").glob("*.md"), key=lambda f: f.name.lower())
        if not files:
            return []
        out = base / "lernen" / "quellen.json"
        listing = "\n".join(f"- {f.name} ({f.stat().st_size // 1024} KB): {(_txt(f, 600).split('---', 2)[-1]).strip()[:220]!r}"
                            for f in files)

        def apply(o):
            names = {f.name for f in files}
            o["quellen"] = [q for q in o["quellen"] if q["datei"] in names]
            o.update({"course_id": cid, "kurs": c["name"], "erstellt": _today().isoformat()})
            write_json(out, o)
        return [Task(f"lernquellen:{cid}", f"Lernmaterial erkennen {c['name']}", 3, [listing],
                     f"""Aufgabe: Ordne die Dateien des Kurses „{c['name']}“ ein. 'vorlesung' = Folien/Unterlagen einer Sitzung oder eines
Kapitels, die prüfungsrelevanten Stoff enthalten. 'lektuere' = Artikel, Bücher, Berichte, Fallmaterial. 'uebung' = Übungsblätter.
'organisatorisch' = NUR Syllabus, Teams, Termine, Bewertungsraster ohne Fachinhalt. Folien der ersten Sitzung mit
Kursüberblick UND Fachinhalten (Definitionen, Modelle) = 'vorlesung'. Rechenbeispiele/Übungsblätter = 'uebung'. 'titel' = Thema der Datei (kurz).
'kurssprache' = Sprache der Unterlagen. Dateien (Name, Größe, Anfang):
{listing}""",
                     SCHEMA_QUELLEN, apply, adopt=lambda: out.exists())]

    def _t_kapitel(self, cid, c, base) -> list[Task]:
        q = read_json(base / "lernen" / "quellen.json", {}) or {}
        lern = base / "lernen" / "lernstoff.json"
        existing = read_json(lern, {}) or {}
        manual_files = {ch.get("datei") for ch in existing.get("kapitel", []) if not existing.get("pipeline")}
        course_lang = q.get("kurssprache", "en")
        T = []
        for src in [x for x in q.get("quellen", []) if x["art"] == "vorlesung"]:
            f = base / "dateien" / src["datei"]
            if not f.exists() or src["datei"] in manual_files:
                continue
            body = _txt(f).split("---", 2)[-1]
            if len(re.sub(r"\s+|#+ (Seite|Folie) \d+", "", body)) < 600:     # (almost) empty file: no cards from nothing
                continue
            chid = "f" + _slug(src["datei"])
            outp = base / "lernen" / "kapitel" / f"{chid}.json"

            def apply(o, src=src, chid=chid, outp=outp):
                o.update({"id": chid, "datei": src["datei"], "nummer": src.get("nummer"), "titel_datei": src["titel"],
                          "datum": src["datei"][:10] if re.match(r"\d{4}-\d{2}-\d{2}", src["datei"]) else None})
                write_json(outp, o)
                self._assemble_lernstoff(cid, c, base, course_lang)
            same = course_lang == self.lang
            T.append(Task(f"kapitel:{cid}:{src['datei']}", f"Lernkarten {c['name']} · {src['titel']}", 5, [_txt(f)],
                          f"""Aufgabe: Erstelle Lernmaterial aus der Datei „{self.store.rel(f)}“ (Kurs „{c['name']}“). Lies sie vollständig.
- titel: Thema der Sitzung/des Kapitels
- kurz: 4–7 Kernaussagen (Definitionen, Modelle, Listen, Zahlen), prüfungsrelevant, je 1–2 Sätze
- karten: 6–9 Karten, gemischt: 'open' (Frage + Musterantwort), 'mc' (4 Optionen, c = Index der richtigen), 'tf' (Aussage, c = true/false).
  Nur Inhalte dieser Datei; s = Seiten-/Foliennummer („## Seite N“ / „## Folie N“) als Beleg. Keine Fragen zu Organisatorischem, Personen im Raum oder Übungen ohne Lösung.
Jedes Textfeld ist ein Paar [Kurssprache ({course_lang}), Nutzersprache ({self.lang})]{' – bei gleicher Sprache zweimal derselbe Text' if same else ''}.""",
                          SCHEMA_KAPITEL, apply, adopt=lambda outp=outp: outp.exists(), extra_check=_check_kapitel))
        return T

    def _assemble_lernstoff(self, cid, c, base, course_lang):
        """lernstoff.json = hand-made chapters (kept as they are, progress stays valid) + pipeline chapters."""
        with self._lock:
            lern = base / "lernen" / "lernstoff.json"
            old = read_json(lern, {}) or {}
            manual = [ch for ch in old.get("kapitel", []) if not ch.get("pipeline")] if not old.get("pipeline") else \
                     [ch for ch in old.get("kapitel", []) if not ch.get("pipeline")]
            gen = []
            for f in sorted((base / "lernen" / "kapitel").glob("*.json")):
                ch = read_json(f, {})
                if not ch or "karten" not in ch:
                    continue
                n = ch.get("nummer")
                gen.append({"id": ch["id"], "kapitel": int(n) if n and str(n).isdigit() else (n or "–"),
                            "sitzung": None, "datum": ch.get("datum") or "", "datei": ch["datei"], "titel": ch["titel"],
                            "kurz": ch["kurz"], "karten": ch["karten"], "pipeline": True})
            allk = manual + gen
            allk.sort(key=lambda x: (x.get("datum") or "9999", str(x.get("kapitel")).zfill(4)))
            data = {k: v for k, v in old.items() if k not in ("kapitel",)}
            data.update({"schicht": 3, "course_id": cid, "kurs": c["name"], "sprachen": old.get("sprachen") or [course_lang, self.lang],
                         "erstellt": _today().isoformat(), "kapitel": allk})
            data.setdefault("erstellt_von", f"Claude Code (KI-Pipeline {PROMPT_VERSION}) aus dem Volltext der Folien")
            data.setdefault("regel", "Nur Inhalte der Folien. s = Folienseite als Beleg.")
            write_json(lern, data)

    def _t_projekte(self) -> list[Task]:
        rows = []
        for cid, c, base in self.courses():
            if c.get("info"):
                continue
            # Canvas marks a group assignment itself (group_category_id) – found whatever it is called
            ag = self.raw(cid, "assignment_groups.json", []) or []
            grp_ids = {a.get("id") for g in (ag if isinstance(ag, list) else []) for a in g.get("assignments", []) if a.get("group_category_id")}
            for a in self._open_assignments(cid):
                if a["id"] in grp_ids or re.search(r"group|team|project|projekt|presentation|präsentation", f"{a['name']} {a['gruppe']}", re.I):
                    rows.append({"course_id": cid, "kurs": c["name"], **a})
        regeln = read_json(self.store.system("kursregeln.json"), {}) or {}
        finals = {cid: [p for p in (r.get("pruefungen") or []) if re.search(r"group|gruppe|team|präsent|presentation", json.dumps(p, ensure_ascii=False), re.I)]
                  for cid, r in regeln.items() if isinstance(r, dict)}
        finals = {k: v for k, v in finals.items() if v}
        path = self.store.system("projekte.json")
        existing = read_json(path, {}) or {}
        # A group project that exists only as a graded part in the syllabus ("Team Project 30 %") and has no Canvas
        # assignment was never found. Only for courses without any project and without a candidate above – the
        # payload (and with it the fingerprint) stays the same for everybody else.
        teile = syllabus_gruppenteile(regeln, {r["course_id"] for r in rows} | {int(k) for k in finals if str(k).isdigit()}
                                      | {p.get("course_id") for p in existing.get("projekte", [])})
        names = {cid: c["name"] for cid, c, _ in self.courses()}
        teile = {str(cid): {"kurs": names[cid], "notenteile": v} for cid, v in teile.items() if cid in names}
        if not rows and not finals and not teile:
            return []
        payload = json.dumps({"aufgaben": rows, "pruefungen_als_gruppenarbeit": finals,
                              **({"notenteile_laut_syllabus": teile} if teile else {})}, ensure_ascii=False, indent=0)

        def apply(o):
            with self._lock:
                cur = read_json(path, {}) or {}
                # existing projects (hand-made AND earlier pipeline ones) are kept unchanged: their step ids carry
                # the user's ✓ marks – regenerating would shift them. Only projects not known yet are added.
                keep = list(cur.get("projekte", []))
                have = {(p.get("course_id"), p.get("task_id")) for p in keep}
                have_ids = {p.get("id") for p in keep}
                # same course + same deadline day = the same project under another name (e.g. made from the syllabus
                # first, then found again as a Canvas group assignment) – never a second card
                have_day = {(p.get("course_id"), str(p.get("frist") or "")[:10]) for p in keep if p.get("frist")}
                new = []
                for p in o["projekte"]:
                    pid = f"c{p['course_id']}-{p['task_id'] or _slug(p['titel'])}"
                    if (p["course_id"], p["task_id"]) in have or pid in have_ids or (p["course_id"], str(p.get("frist") or "")[:10]) in have_day:
                        continue
                    p.update({"id": pid, "pipeline": True,
                              "schritte": [{"id": f"s{i + 1}", **s} for i, s in enumerate(p["schritte"])]})
                    new.append(p)
                cur.update({"erstellt": _today().isoformat(), "projekte": keep + new})
                cur.setdefault("erstellt_von", f"Claude Code (KI-Pipeline {PROMPT_VERSION})")
                cur.setdefault("regel", "Schritte aus den Anforderungen abgeleitet. Fehlt die Quelle: 'unbekannt' statt raten.")
                write_json(path, cur)
        return [Task("projekte", "Gruppenprojekte + Teilschritte", 4, [payload],
                     f"""Aufgabe: Erkenne die Gruppenprojekte (Team-/Gruppenarbeiten, Gruppenpräsentationen) und zerlege jedes in konkrete,
abhakbare Teilschritte in der Reihenfolge der Arbeit (aus den Anforderungen abgeleitet, Fristen als JJJJ-MM-TT oder ISO-Zeit).
Lies bei Bedarf die Syllabus-Dateien (3_kurse/<Kurs>/syllabus.md) und in der Beschreibung genannte Dateien in 3_kurse/<Kurs>/dateien/.
„notenteile_laut_syllabus“ = Notenteile, die der Syllabus als Gruppen-/Projektarbeit nennt, zu denen es aber keine Canvas-Aufgabe
gibt: lies den Syllabus des Kurses und lege das Projekt an (task_id = null), wenn es wirklich eine Gruppen-/Projektarbeit ist.
Team = nur wenn eine Quelle die Mitglieder nennt (sonst leere Liste + in 'unbekannt'). Thema nur wenn genannt.
'anteil' = Anteil an der Kursnote laut Quelle, sonst „unbekannt“. 'frist' = Abgabe/Präsentation (ISO). Texte auf {LANG_NAME.get(self.lang, self.lang)}.
Schritt-Texte zeitlos formulieren: keine Momentaufnahmen wie „(Stand: 21)“ oder „bisher 3 von 5“ – der Fortschritt wird separat erfasst.
Kandidaten (JSON):
{payload}""",
                     SCHEMA_PROJEKTE, apply, adopt=lambda: bool(existing.get("projekte")),
                     extra_check=_check_dates)]

    def _t_projektstand(self) -> list[Task]:
        """Project steps done? Judged from the student's own files (project folders) + Canvas submission status.
        Only ADDS ticks (marked 'KI'), never removes the student's ✓/✕. Submission steps only via Canvas."""
        root = self.eigene_root
        eigen = read_json(self.store.system("eigene_dateien.json"), {}) or {}
        projs = (read_json(self.store.system("projekte.json"), {}) or {}).get("projekte", [])
        if not root or not root.is_dir() or not projs:
            return []
        done_p = self.store.student("erledigt.json")
        T = []
        for p in projs:
            files = (eigen.get("projekte") or {}).get(p["id"], {}).get("neueste") or []
            if not files:
                continue
            submitted = None
            if p.get("task_id"):
                for g in self.raw(p["course_id"], "assignment_groups.json", []) or []:
                    for a in g.get("assignments", []) if isinstance(g, dict) else []:
                        if a.get("id") == p["task_id"]:
                            sub = a.get("submission") or {}
                            submitted = sub.get("workflow_state") in ("submitted", "graded", "pending_review")
            done = read_json(done_p, {}) or {}
            open_steps = [s for s in p["schritte"] if not done.get(f"proj:{p['id']}:{s['id']}")]
            if not open_steps:
                continue
            listing = "\n".join(f"- {f['pfad']} ({f['typ']}, geändert {f['geaendert'][:10]}, {f['kb']} KB)" for f in files)
            steps = "\n".join(f"- {s['id']}: {s['text']}" for s in open_steps)

            def apply(o, p=p, open_ids={s["id"] for s in open_steps}, submitted=submitted):
                with self._lock:
                    d = read_json(done_p, {}) or {}
                    for x in o["schritte"]:
                        k = f"proj:{p['id']}:{x['id']}"
                        if x["id"] in open_ids and x["erledigt"] and k not in d:      # never overwrite the student's marks
                            d[k] = {"status": "erledigt", "zeit": datetime.now().isoformat(timespec="seconds"),
                                    "text": f"{p['titel']} · " + next((s["text"] for s in p["schritte"] if s["id"] == x["id"]), ""),
                                    "von": "KI", "beleg": x["beleg"][:300]}
                    write_json(done_p, d)
            T.append(Task(f"projektstand:{p['id']}", f"Projektstand {p['titel']}", 4,
                          ["v1", steps, listing, str(submitted)],
                          f"""Aufgabe: Prüfe für das Gruppenprojekt „{p['titel']}“, welche der OFFENEN Schritte schon erledigt sind.
Grundlage: die eigenen Dateien des Studierenden (absolute Basis: {root}) – Pfade unten relativ dazu; öffne Dateien bei Bedarf mit Read.
Canvas-Abgabe dieser Aufgabe: {'abgegeben' if submitted else 'NICHT abgegeben' if submitted is False else 'unbekannt'}.
Regeln: erledigt=true NUR mit klarem Beleg (Datei existiert mit passendem Inhalt, z. B. fertige PPT/Word). Schritte mit
„abgeben/hochladen/einreichen/Abgabe“ NUR erledigt, wenn die Canvas-Abgabe oben „abgegeben“ ist. Präsentieren/Proben nur mit Beleg.
Im Zweifel erledigt=false. 'beleg' = kurz, welche Datei/was du gesehen hast.
Offene Schritte:
{steps}
Dateien:
{listing}""",
                          {"type": "object", "required": ["schritte"], "properties": {"schritte": {"type": "array", "items": {
                              "type": "object", "required": ["id", "erledigt", "beleg"], "properties": {
                                  "id": S_STR, "erledigt": {"type": "boolean"}, "beleg": S_STR}}}}},
                          apply, add_dirs=[root]))
        return T

    def _t_schulmail(self) -> list[Task]:
        """School mail inbox (Outlook web etc.) via Claude in Chrome – list view only (opening would mark as read).
        3x per day. Canvas notification mails are skipped (the software has Canvas directly)."""
        rel = self.settings.get("releases") or {}
        tech = self.settings.get("technik") or {}
        if not rel.get("school_mail") or tech.get("chrome") is False:
            return []
        url = tech.get("mail_url") or "https://outlook.office.com/mail/"
        now = datetime.now()
        bucket = f"{now.date().isoformat()}-{0 if now.hour < 12 else 1 if now.hour < 18 else 2}"
        uni = (self.settings.get("layer2") or {}).get("university") or "Hochschule"
        mdir = self.store.uni_dir(uni) / "mail"

        def apply(o):
            from . import nachrichten
            for m in o["mails"]:
                if nachrichten.skip_mail(self.store, m):       # Canvas notifications, ads, login codes: never stored
                    continue
                d = m.get("datum") or _today().isoformat()
                p = mdir / f"{d}_{safe_name(m['betreff'] or 'Mail', 60)}.md"
                if not p.exists():
                    write_md(p, {"schicht": 2, "quelle": "Schulmail (Liste, Vorschau)", "von": m["von"], "datum": d,
                                 "kategorie": m["kategorie"]}, f"# {m['betreff']}\n\nVon: {m['von']}\n\n{m['vorschau']}")
        return [Task(f"schulmail:{bucket}", "Schulmail lesen (nur Liste)", 6, [bucket],
                     f"""Öffne in Chrome einen NEUEN Tab mit {url} (Schul-Mail des Nutzers). Lies NUR die Nachrichtenliste des Posteingangs
(Absender, Betreff, Datum, sichtbare Vorschauzeile) der letzten 4 Tage – auch die Registerkarte „Other/Sonstige“, falls vorhanden.
Öffne KEINE Nachricht (sonst wird sie als gelesen markiert), lösche/verschiebe nichts, ändere nichts. Schließe danach den Tab.
kategorie: 'canvas_benachrichtigung' (von Canvas verschickt – auch wenn als Absender ein Kurs oder eine Lehrkraft steht:
erkennbar an „View announcement“, „Update your notification settings“ oder Absender Instructure/notifications),
'konto' (Anmeldecodes, Bestätigungscodes, Passwort-/Sicherheitsmeldungen irgendeines Dienstes – Codes NIE wiedergeben),
'prof' (Lehrkraft schreibt direkt), 'verwaltung' (Hochschule, Student Services, Studiengang),
'werbung' (Newsletter, Werbung, Umfragen Dritter), 'sonstiges'. datum als JJJJ-MM-TT.
Ist die Mail nicht angemeldet: mails = [] und angemeldet = false.""",
                     {"type": "object", "required": ["angemeldet", "mails"], "properties": {
                         "angemeldet": {"type": "boolean"},
                         "mails": {"type": "array", "items": {"type": "object", "required": ["von", "betreff", "datum", "vorschau", "kategorie"],
                                   "properties": {"von": S_STR, "betreff": S_STR, "datum": S_DATE, "vorschau": S_STR,
                                                  "kategorie": {"type": "string", "enum": ["canvas_benachrichtigung", "konto", "prof", "verwaltung", "werbung", "sonstiges"]}}}}}},
                     apply, tools="", chrome=True, extra_check=lambda o: _check_dates(o, keys=("datum",)))]

    def _t_hinweise(self) -> list[Task]:
        """New messages (Canvas inbox, school mail, announcements) -> what matters: deadlines, exam formats, changes."""
        from . import nachrichten
        state = read_json(self.store.system("hinweise.json"), {}) or {}
        files = nachrichten.recent_files(self.store, state.get("bis"))
        if not files:
            return []
        listing = "\n".join(self.store.rel(f) for f in files)
        courses = {cid: c["name"] for cid, c, _ in self.courses() if not c.get("info")}
        stamp = datetime.now().isoformat(timespec="seconds")
        path = self.store.system("hinweise.json")

        def apply(o):
            with self._lock:
                cur = read_json(path, {}) or {}
                for h in o["hinweise"]:
                    # the same news often arrives twice (Canvas announcement + its notification mail, reminder mails):
                    # one notice per event, not one per source
                    if not any(same_notice(h, old) for old in cur.get("liste", [])):
                        h["erkannt"] = stamp
                        cur.setdefault("liste", []).append(h)
                cur["bis"] = stamp
                write_json(path, cur)
        return [Task("hinweise", "Neue Nachrichten auswerten", 7, [listing] + [_txt(f, 4000) for f in files],
                     f"""Aufgabe: Werte diese NEUEN Nachrichten aus (Canvas-Inbox, Schulmail, Ankündigungen). Lies die Dateien.
Gib nur zurück, was für den Studierenden zählt:
- 'frist': neue/geänderte Abgabefrist · 'pruefungsformat': Aufbau einer Prüfung (z. B. „10 MC, 4 kurze, 2 lange Fragen“, erlaubte Hilfsmittel, Stoff)
- 'termin_aenderung': Raum/Zeit geändert, Zusatztermin · 'ausfall': Sitzung fällt aus · 'aufgabe': etwas vorbereiten/mitbringen/anmelden
- 'info': sonst wirklich Wichtiges (Noten veröffentlicht, Paper Show, Finals-Anmeldung)
Events mit Anmeldung (z. B. Erasmus-Punkte, CEO Talks, Workshops): art='aufgabe', Text „anmelden: …“, datum = Anmeldeschluss, sonst Eventdatum.
Nichts Doppeltes, keine Werbung, keine reinen Grüße. course_id aus dieser Liste, sonst null: {json.dumps(courses, ensure_ascii=False)}
'datum' = Datum des Ereignisses (JJJJ-MM-TT) oder null. 'text' auf {LANG_NAME.get(self.lang, self.lang)} (kurz, Handlung vorne), 'text_en' auf Englisch.
'quelle' = Dateipfad. Dateien:
{listing}""",
                     {"type": "object", "required": ["hinweise"], "properties": {"hinweise": {"type": "array", "items": {
                         "type": "object", "required": ["art", "course_id", "datum", "text", "text_en", "quelle"], "properties": {
                             "art": {"type": "string", "enum": ["frist", "pruefungsformat", "termin_aenderung", "ausfall", "aufgabe", "info"]},
                             "course_id": {"type": ["integer", "null"]}, "datum": S_DATE, "text": S_STR, "text_en": S_STR, "quelle": S_STR}}}}},
                     apply, extra_check=_check_dates)]

    def _t_feedback(self) -> list[Task]:
        """Recurring strengths/weaknesses from teacher comments – only courses with enough comments."""
        from . import feedback as fb
        data = fb.collected(self.store)
        names = {cid: c["name"] for cid, c, _ in self.courses()}
        rows = {cid: [{"aufgabe": r["aufgabe"], "punkte": r["punkte"], "von": r["von"], "kommentare": [k["text"] for k in r["kommentare"]]}
                      for r in rs] for cid, rs in data.items()}
        enough = {cid: rs for cid, rs in rows.items() if sum(len(r["kommentare"]) for r in rs) >= fb.MIN_COMMENTS}
        path = self.store.student("feedback.json")
        if not enough:
            if rows:   # thin data: no AI call, honest status only
                write_json(path, {"stand": _today().isoformat(), "kurse": {}, "hinweis": f"unter {fb.MIN_COMMENTS} Kommentaren pro Kurs – noch nicht beurteilbar"})
            return []
        payload = json.dumps({names.get(c, str(c)) + f" (id {c})": rs for c, rs in enough.items()}, ensure_ascii=False, indent=0)

        def apply(o):
            write_json(path, {"stand": _today().isoformat(), "kurse": {str(k["course_id"]): k for k in o["kurse"]},
                              "allgemein": o["allgemein"], "hinweis": None})
        return [Task("feedback", "Feedback-Muster erkennen", 2, [payload],
                     f"""Aufgabe: Finde in den Kommentaren der Lehrkräfte WIEDERKEHRENDE Stärken und Schwächen des Studierenden.
Nur was mindestens zweimal vorkommt oder klar ein Muster ist; einzelne Bemerkungen nicht zum Muster machen.
Je Kurs: staerken, schwaechen, tipp (eine konkrete Handlung für die nächste Abgabe). 'allgemein': kursübergreifende Muster.
Texte auf {LANG_NAME.get(self.lang, self.lang)}, kurz, mit Bezug auf die Kommentare. Daten (JSON):
{payload}""",
                     {"type": "object", "required": ["kurse", "allgemein"], "properties": {
                         "kurse": {"type": "array", "items": {"type": "object", "required": ["course_id", "staerken", "schwaechen", "tipp"], "properties": {
                             "course_id": {"type": "integer"}, "staerken": {"type": "array", "items": S_STR},
                             "schwaechen": {"type": "array", "items": S_STR}, "tipp": S_STRN}}},
                         "allgemein": {"type": "array", "items": S_STR}}},
                     apply)]

    def _rollcall_tools(self) -> dict:
        """{course_id: external tool id} of Roll Call/Attendance (found via the official Canvas API, cached)."""
        cache = self.store.raw("rollcall_tools.json")
        have = read_json(cache, {}) or {}
        ids = [str(cid) for cid, c, _ in self.courses() if not c.get("info")]
        if self.cv and any(i not in have for i in ids):
            for i in ids:
                if i in have:
                    continue
                tools = self.cv.get_all(f"courses/{i}/external_tools", {"include_parents": "true"})
                hit = next((t for t in tools if isinstance(tools, list) and re.search(r"rollcall|attendance", f"{t.get('url', '')} {t.get('name', '')}", re.I)), None) \
                    if isinstance(tools, list) else None
                have[i] = hit["id"] if hit else None
            write_json(cache, have)
        return have

    def _t_anwesenheit(self) -> list[Task]:
        """Roll Call is only visible in the browser -> Claude in Chrome reads the student view (read-only).
        Re-read a course only when a class has taken place since the last reading."""
        rel = self.settings.get("releases") or {}
        tech = self.settings.get("technik") or {}
        if rel.get("attendance") is False or tech.get("chrome") is False:
            return []
        tools = self._rollcall_tools()
        canvas = ((tech.get("canvas_url")) or "").rstrip("/")
        path = self.store.system("anwesenheit.json")
        now = datetime.now().isoformat(timespec="minutes")
        T = []
        for cid, c, base in self.courses():
            tid = tools.get(str(cid))
            if c.get("info") or not tid or not canvas:
                continue
            ev = self.raw(cid, "events.json", []) or []
            past = sorted(e.get("start_at") or "" for e in (ev if isinstance(ev, list) else []) if (e.get("start_at") or "9") < now)
            if not past:
                continue
            url = f"{canvas}/courses/{cid}/external_tools/{tid}"

            def apply(o, cid=cid):
                if not o.get("gelesen") or o.get("tage") is None:
                    raise ValueError("Roll Call nicht lesbar: " + o.get("hinweis", ""))
                with self._lock:
                    data = read_json(path, {}) or {}
                    data.setdefault("_info", "Roll Call (Instructure), Studierenden-Ansicht im Browser (Claude in Chrome). Einheit = Tage. Art: gemessen.")
                    data.setdefault("kurse", {})[str(cid)] = {k: o[k] for k in ("tage", "anwesend", "abwesend", "zu_spaet")}
                    data["kurse"][str(cid)]["gelesen"] = _today().isoformat()
                    data["stand"] = _today().isoformat()
                    write_json(path, data)
            T.append(Task(f"anwesenheit:{cid}", f"Roll Call {c['name']}", 6, [past[-1][:10]],
                          f"""Öffne in Chrome einen NEUEN Tab mit {url} (Roll Call / Attendance, Studierenden-Ansicht).
Warte, bis die Seite geladen ist (Roll Call lädt in einem iframe). Lies MEINE Anwesenheits-Zusammenfassung ab:
Termine/Tage gesamt, anwesend (present), abwesend (absent), zu spät (late). Schließe danach den Tab.
Ändere nichts, klicke nur zum Lesen. Ist die Seite nicht lesbar (Login, Fehler), gelesen = false und Grund in 'hinweis'.""",
                          {"type": "object", "required": ["gelesen", "tage", "anwesend", "abwesend", "zu_spaet", "hinweis"], "properties": {
                              "gelesen": {"type": "boolean"}, "tage": {"type": ["integer", "null"]}, "anwesend": {"type": ["integer", "null"]},
                              "abwesend": {"type": ["integer", "null"]}, "zu_spaet": {"type": ["integer", "null"]}, "hinweis": S_STR}},
                          apply, adopt=lambda cid=cid: str(cid) in ((read_json(path, {}) or {}).get("kurse") or {}),
                          tools="", chrome=True, model=DEFAULT_MODEL))
        return T

    # ---------- run
    def plan(self) -> list[tuple[Task, str]]:
        """[(task, reason)] that need a call. Adopts existing hand-made output (no call)."""
        todo = []
        for t in self.tasks():
            s = self.kstate.get(t.key) or {}
            if self.erneut and t.key.startswith(self.erneut):
                todo.append((t, "erneut"))
                continue
            if s.get("fp") == t.fp and s.get("ok"):
                continue
            if not s and t.adopt():
                self.kstate[t.key] = {"fp": t.fp, "ok": True, "zeit": datetime.now().isoformat(timespec="seconds"), "uebernommen": True}
                continue
            todo.append((t, "neu" if not s else "geändert" if s.get("fp") != t.fp else "wiederholen"))
        write_json(self.state_path, self.kstate)
        return todo

    def offen(self, tasks: list | None = None) -> list[tuple[Task, str]]:
        """Like plan(), but changes nothing (no adoption written, no call): what a run would still have to do.
        For the status display – safe while a run is working."""
        todo = []
        for t in (self.tasks() if tasks is None else tasks):
            s = self.kstate.get(t.key) or {}
            if s.get("fp") == t.fp and s.get("ok"):
                continue
            if not s and t.adopt():
                continue
            todo.append((t, "neu" if not s else "geändert" if s.get("fp") != t.fp else "wiederholen"))
        return todo

    def run_one(self, t: Task) -> dict:
        prompt, err_note, busy = t.prompt, "", 0
        attempt = 0
        while attempt <= RETRIES:
            try:
                out, meta = call_claude(prompt + err_note, t.schema, self.store.root, t.model, tools=t.tools, chrome=t.chrome,
                                        add_dirs=t.add_dirs)
            except KIError as e:
                if e.kind == "ueberlastet" and busy < 3:      # transient: wait and try again (does not count as attempt)
                    busy += 1
                    time.sleep(20 * busy)
                    continue
                return {"ok": False, "art": e.kind, "fehler": e.msg}
            attempt += 1
            errs = validate(out, t.schema) + (t.extra_check(out) if isinstance(out, dict) else [])
            if not errs:
                try:
                    t.apply(out)
                except Exception as e:      # never crash the whole run because of one task
                    return {"ok": False, "art": "speichern", "fehler": repr(e)[:300], **meta}
                return {"ok": True, **meta}
            err_note = "\n\nDeine letzte Antwort war ungültig – korrigiere genau diese Punkte:\n- " + "\n- ".join(errs[:10])
        return {"ok": False, "art": "ungueltig", "fehler": "; ".join(errs[:5])}

    def run(self, max_minutes: float = 25, workers: int = 2, only: str | None = None, limit: int | None = None) -> dict:
        todo = [(t, r) for t, r in self.plan() if not only or t.key.startswith(only)]
        if limit:
            todo = todo[:limit]
        rep = {"geplant": len(todo), "ok": 0, "fehler": 0, "abgebrochen": None, "aufgaben": []}
        if not todo:
            return rep
        if not find_claude():
            rep["abgebrochen"] = "nicht_installiert"
            self._record_global("nicht_installiert", "Claude Code wurde nicht gefunden.")
            return rep
        # the plan of the user must survive: pause after "limit reached", and a ceiling for the AI time per day
        lf = self.kstate.get("_lauf") or {}
        try:
            seit = (datetime.now() - datetime.fromisoformat(lf["zeit"])).total_seconds() / 60 if lf.get("abbruch") == "limit" else None
        except (KeyError, ValueError, TypeError):
            seit = None
        if seit is not None and seit < LIMIT_PAUSE_MIN:
            rep["abgebrochen"] = "limit"            # _lauf stays as it is: the pause ends LIMIT_PAUSE_MIN after the hit
            return rep
        try:
            grenze = float(self.settings.get("ki_tagesgrenze_minuten", TAG_MINUTEN)) * 60
        except (TypeError, ValueError):
            grenze = TAG_MINUTEN * 60
        used = {"s": verbrauch_heute(self.store), "voll": False}
        if used["s"] >= grenze:
            rep["abgebrochen"] = "tagesgrenze"
            self._record_global("tagesgrenze", None)
            return rep
        deadline = time.time() + max_minutes * 60
        stop = {"kind": None}
        log_path = self.store.system("ki_log.jsonl")
        probe = {"ok": None}

        def wirklich_abgemeldet() -> bool:
            """"not logged in" is read from words in the error text – a page that says "login" in a Chrome step looks
            the same. One tiny call settles it (once per run) before the whole run is stopped."""
            if probe["ok"] is None:
                try:
                    call_claude("Antworte mit ok=true.", {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
                                self.store.root, tools="", timeout=120)
                    probe["ok"] = True
                except KIError as e:
                    probe["ok"] = e.kind not in ("nicht_angemeldet", "nicht_installiert")
            return not probe["ok"]

        def work(item):
            t, reason = item
            if stop["kind"] or time.time() > deadline:
                return t, None
            if used["s"] >= grenze:
                used["voll"] = True
                return t, None
            self.log(f"  KI: {t.titel} ({reason}) …")
            res = self.run_one(t)
            if not res["ok"] and res.get("art") == "nicht_angemeldet" and not wirklich_abgemeldet():
                res["art"] = "fehler"               # Claude is logged in: this step failed for another reason
            if not res["ok"] and res.get("art") in ("nicht_angemeldet", "limit", "nicht_installiert"):
                stop["kind"] = res["art"]
            return t, res

        # tasks with lower prio first; chapters depend on lernquellen -> run in prio waves
        for prio in (0, 1, 2, 3, 4, 5, 6, 7):
            wave = [x for x in todo if x[0].prio == prio]
            # attendance: one round per day (a second one only if the first failed) – not a new try every hour
            anw = [x for x in wave if x[0].key.startswith("anwesenheit:")]
            if anw:
                a = self.kstate.get("_anwesenheit") or {}
                heute = _today().isoformat()
                if a.get("tag") == heute and not (a.get("fehler") and a.get("runden", 0) < 2):
                    wave = [x for x in wave if x not in anw]
                    anw = []
            if any(x[0].chrome for x in wave) and time.time() < deadline and not stop["kind"]:
                if chrome_bereit(self.settings, self.log):      # shown on the overview that day: Chrome did not open by magic
                    self.kstate["_chrome"] = {"zeit": datetime.now().isoformat(timespec="minutes"),
                                              "wofuer": "anwesenheit" if anw else "schulmail"}
                    write_json(self.state_path, self.kstate)
            anw_fehler = 0
            with ThreadPoolExecutor(max_workers=1 if prio == 6 else max(1, workers)) as ex:   # 6 = Chrome: one browser
                for t, res in ex.map(work, wave):
                    if res is None:
                        continue
                    entry = {"zeit": datetime.now().isoformat(timespec="seconds"), "aufgabe": t.key, **res}
                    with self._lock:
                        with open(log_path, "a", encoding="utf-8") as f:
                            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                        s = self.kstate.get(t.key) or {}
                        if res["ok"]:
                            self.kstate[t.key] = {"fp": t.fp, "ok": True, "zeit": entry["zeit"]}
                            rep["ok"] += 1
                        else:
                            self.kstate[t.key] = {"fp": s.get("fp"), "ok": False, "zeit": entry["zeit"], "art": res.get("art"),
                                                  "fehler": res.get("fehler"), "versuche": s.get("versuche", 0) + 1, "titel": t.titel}
                            rep["fehler"] += 1
                            anw_fehler += t.key.startswith("anwesenheit:")
                        used["s"] += float(res.get("sekunden") or 0)
                        write_json(self.state_path, self.kstate)
                    rep["aufgaben"].append({"aufgabe": t.titel, "ok": res["ok"], "art": res.get("art")})
                    self.log(f"    {'✓' if res['ok'] else '✗ ' + str(res.get('art'))} {t.titel} ({res.get('sekunden', '–')} s)")
            if anw:
                a = self.kstate.get("_anwesenheit") or {}
                heute = _today().isoformat()
                self.kstate["_anwesenheit"] = {"tag": heute, "runden": (a.get("runden", 0) if a.get("tag") == heute else 0) + 1,
                                               "fehler": bool(anw_fehler)}
                write_json(self.state_path, self.kstate)
            if stop["kind"]:
                rep["abgebrochen"] = stop["kind"]
                break
            if used["voll"]:
                rep["abgebrochen"] = "tagesgrenze"
                break
            if prio in (3, 6):  # outputs of this wave create new tasks (sources -> chapters, mail -> hinweise)
                known = {x.key for x, _ in todo}
                todo += [(t, r) for t, r in self.plan() if t.prio > prio and (not only or t.key.startswith(only))
                         and t.key not in known]
                if limit:
                    todo = todo[:limit]
                rep["geplant"] = len(todo)
            if time.time() > deadline:
                rep["abgebrochen"] = "zeit"
                break
        self._record_global(rep["abgebrochen"], None)
        return rep

    def _record_global(self, kind, msg):
        self.kstate["_lauf"] = {"zeit": datetime.now().isoformat(timespec="seconds"), "abbruch": kind, "hinweis": msg}
        write_json(self.state_path, self.kstate)


def status(store: Store) -> dict:
    """For dashboard/briefing: open + failed AI tasks."""
    ks = read_json(store.system("ki_state.json"), {}) or {}
    failed = [{"titel": v.get("titel", k), "art": v.get("art"), "fehler": v.get("fehler"), "versuche": v.get("versuche")}
              for k, v in ks.items() if not k.startswith("_") and isinstance(v, dict) and not v.get("ok")]
    return {"fehlgeschlagen": failed, "lauf": ks.get("_lauf"), "claude": bool(find_claude()), "chrome": ks.get("_chrome")}
