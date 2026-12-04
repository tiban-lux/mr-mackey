"""Etappe 1 – Einrichtung (architecture 01_Einrichtung): everything asked once, up front.

Interactive by default; every answer can also be passed as an argument
(used for tests and later by the Claude Code setup assistant).
"""
from __future__ import annotations

import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import config as cfgmod
from .canvas import Canvas, CanvasError
from .storage import Store, write_json, write_md

T = {
    "de": {
        "hello": "Mr. Mackey – Einrichtung. Alles wird einmal abgefragt, danach keine Rückfragen mehr.",
        "canvas_url": "Canvas-Adresse (z. B. https://lsb.instructure.com)",
        "token_how": "Canvas → Konto → Einstellungen → 'Neues Access-Token'. Token einfügen ODER Pfad zu einer Token-Datei",
        "token_ok": "Canvas verbunden als",
        "token_bad": "Token funktioniert nicht",
        "data_dir": "Wo soll Mr. Mackey deine Daten ablegen? (Enter = vorgeschlagener Ordner)",
        "office": "Office lokal gefunden",
        "office_no": "Office lokal nicht gefunden → Browser",
        "chrome": "Claude in Chrome installiert und bei Canvas + Microsoft angemeldet?",
        "obsidian": "Obsidian zum Ansehen nutzen? (optional)",
        "rel_head": "Freigaben – empfohlen: alles lesen, eigener Bereich ohne Rückfrage, Nachrichten an andere nur nach Bestätigung.",
        "rel_all": "Empfehlung übernehmen?",
        "rel_q": "Freigabe",
        "channels": "Wo sollen Meldungen ankommen? (Reihenfolge = Priorität, Komma) – whatsapp (braucht Claude in Chrome), geraet (Hinweis auf diesem Computer)",
        "brief_morning": "Morgen-Briefing: 1 Std. vor der ersten Veranstaltung, an freien Tagen um (Uhrzeit)",
        "brief_evening": "Abend-Check (nur wenn morgen etwas ansteht) um",
        "brief_week": "Wochen-Briefing am Montagmorgen?",
        "goals": "Ziele (optional, z. B. 'Schnitt 15') – Enter = keine",
        "langs": "Weitere Sprachen für Oberfläche und Inhalte (Kürzel, Komma, z. B. en,fr) – Enter = Vorschlag",
        "brief_lang": "In welcher Sprache sollen die Briefings kommen?",
        "detected": "Erkannt",
        "own": "Wo liegen deine EIGENEN Uni-Dateien (Präsentationen, Notizen, Projekte)? Ordner einfügen oder Enter = überspringen",
        "pointer": "Soll dein Claude Code erfahren, wo deine Uni-Daten liegen (Eintrag in ~/.claude/CLAUDE.md)? Empfohlen",
        "main_device": "Soll DIESES Gerät mitlaufen (holt Canvas + KI, springt ein, wenn das andere aus ist)? Sonst nur anzeigen",
        "done": "Fertig. Ordner angelegt:",
        "new_ok": "Neuen Ordner anlegen?",
        "yes": "j",
    },
    "en": {
        "hello": "Mr. Mackey – setup. Everything is asked once, no questions afterwards.",
        "canvas_url": "Canvas address (e.g. https://lsb.instructure.com)",
        "token_how": "Canvas → Account → Settings → 'New access token'. Paste the token OR a path to a token file",
        "token_ok": "Canvas connected as",
        "token_bad": "Token does not work",
        "data_dir": "Where should Mr. Mackey keep your data? (Enter = suggested folder)",
        "office": "Local Office found",
        "office_no": "Local Office not found → browser",
        "chrome": "Claude in Chrome installed and signed in to Canvas + Microsoft?",
        "obsidian": "Use Obsidian for viewing? (optional)",
        "rel_head": "Permissions – recommended: read everything, own area without asking, messages to others only after confirmation.",
        "rel_all": "Accept the recommendation?",
        "rel_q": "Permission",
        "channels": "Where should notifications arrive? (order = priority, comma) – whatsapp (needs Claude in Chrome), device (notice on this computer)",
        "brief_morning": "Morning briefing: 1 h before the first class, on free days at (time)",
        "brief_evening": "Evening check (only if something is due tomorrow) at",
        "brief_week": "Weekly briefing on Monday morning?",
        "goals": "Goals (optional, e.g. 'average 15') – Enter = none",
        "langs": "More languages for interface and content (codes, comma, e.g. de,fr) – Enter = suggestion",
        "brief_lang": "Which language should the briefings be in?",
        "detected": "Detected",
        "own": "Where are your OWN uni files (slides, notes, projects)? Paste a folder or Enter = skip",
        "pointer": "Should your Claude Code learn where your uni data is (entry in ~/.claude/CLAUDE.md)? Recommended",
        "main_device": "Should THIS device take part (fetches Canvas + AI, steps in when the other is off)? Otherwise view only",
        "done": "Done. Folders created:",
        "new_ok": "Create the new folder?",
        "yes": "y",
    },
}

RELEASES = ["grades", "feedback", "attendance", "school_mail", "canvas_inbox", "download_material", "write_calendar"]
RELEASE_LABEL = {
    "de": {"grades": "Noten", "feedback": "Feedback", "attendance": "Anwesenheit", "school_mail": "Schulmail",
           "canvas_inbox": "Canvas-Inbox", "download_material": "Material herunterladen", "write_calendar": "Kalender schreiben"},
    "en": {"grades": "Grades", "feedback": "Feedback", "attendance": "Attendance", "school_mail": "School mail",
           "canvas_inbox": "Canvas inbox", "download_material": "Download material", "write_calendar": "Write calendar"},
}

OFFICE_PATHS = [
    r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE",
    r"C:\Program Files (x86)\Microsoft Office\root\Office16\EXCEL.EXE",
    "/Applications/Microsoft Excel.app",
]


def detect_office() -> bool:
    return any(Path(p).exists() for p in OFFICE_PATHS)


class Asker:
    def __init__(self, lang: str, answers: dict | None, interactive: bool):
        self.t = T.get(lang, T["en"])
        self.a = answers or {}
        self.interactive = interactive

    def ask(self, key: str, prompt_key: str, default: str = "") -> str:
        if key in self.a and self.a[key] is not None:
            return str(self.a[key])
        if not self.interactive:
            return default
        d = f" [{default}]" if default else ""
        v = input(f"{self.t[prompt_key]}{d}: ").strip()
        return v or default

    def yes(self, key: str, prompt_key: str, default: bool = True) -> bool:
        if key in self.a and self.a[key] is not None:
            return bool(self.a[key])
        if not self.interactive:
            return default
        y = self.t["yes"]
        v = input(f"{self.t[prompt_key]} ({y}/n) [{y if default else 'n'}]: ").strip().lower()
        return default if not v else v.startswith(y)


def detect_context(cv: Canvas, canvas_url: str) -> dict:
    """University / programme / year from Canvas (rule 1: nothing asked that can be detected)."""
    host = urlparse(canvas_url).hostname or ""
    uni = host.split(".")[0].upper() if host else "unknown"
    courses = cv.get_all("courses", {"enrollment_state": "active"})
    names = [c.get("name", "") for c in courses if isinstance(courses, list) and "name" in c]
    prog = None
    for n in names:
        m = re.match(r"\s*([A-Za-z]+)(\d)_", n)
        if m:
            prog = {"programme": m.group(1), "year": int(m.group(2))}
            break
    return {"university": uni, "programme": (prog or {}).get("programme"), "year": (prog or {}).get("year"),
            "active_courses": len(names)}


def default_data_dir() -> Path:
    """Default data folder.
    macOS: local ~/SyllaAI – background jobs (launchd) may be blocked from iCloud Drive by macOS privacy
    protection (TCC). Several devices: choose the iCloud folder on purpose (see README).
    Windows: iCloud Drive / OneDrive if present (no such restriction)."""
    import sys as _sys
    if _sys.platform == "darwin":
        return Path.home() / "SyllaAI"
    win_icloud = Path.home() / "iCloudDrive"
    if win_icloud.is_dir():
        return win_icloud / "SyllaAI"
    od = os.environ.get("OneDrive")
    if od and Path(od).is_dir():
        return Path(od) / "SyllaAI"
    return Path.home() / "SyllaAI"


POINTER_START, POINTER_END = "<!-- SYLLAAI:START -->", "<!-- SYLLAAI:END -->"


def install_claude_pointer(data_dir: Path, lang: str) -> Path:
    """Tell the user's own Claude Code (global ~/.claude/CLAUDE.md) where SyllaAI lives – otherwise a Claude started
    in the home folder knows nothing (tested 22.11.: without pointer 'no data', in the folder everything).
    Idempotent: replaces only the block between the markers, never touches the rest of the file."""
    p = Path.home() / ".claude" / "CLAUDE.md"
    de = lang == "de"
    block = "\n".join([POINTER_START,
        "## Mr. Mackey – Studienassistent" if de else "## Mr. Mackey – study assistant",
        (f"Bei Fragen zu Uni, Kursen, Fristen, Prüfungen, Projekten, Anwesenheit oder Lernen: ZUERST `{data_dir / 'CLAUDE.md'}` lesen "
         "(aktuelle Lage + Regeln + wo was liegt) und mit den Dateien in diesem Ordner arbeiten. Zahlen und Termine nur aus diesen Dateien."
         if de else
         f"For questions about university, courses, deadlines, exams, projects, attendance or studying: FIRST read `{data_dir / 'CLAUDE.md'}` "
         "(current situation + rules + where things are) and work with the files in that folder. Numbers and dates only from those files."),
        ("Programm: `syllaai app` (Dashboard) · `syllaai run` (Daten aktualisieren) · `syllaai status` · `syllaai update` (neue Programmversion installieren)." if de else
         "Program: `syllaai app` (dashboard) · `syllaai run` (refresh data) · `syllaai status` · `syllaai update` (install a new program version)."),
        POINTER_END])
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    if POINTER_START in old and POINTER_END in old:
        new = old.split(POINTER_START)[0] + block + old.split(POINTER_END, 1)[1]
    else:
        new = (old.rstrip() + "\n\n" if old.strip() else "") + block + "\n"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(new, encoding="utf-8")
    # allow reading the data folder without a prompt each time (only this folder; other settings untouched)
    sp = Path.home() / ".claude" / "settings.json"
    try:
        import json as _json
        cfg = _json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
        perm = cfg.setdefault("permissions", {})
        dirs = perm.setdefault("additionalDirectories", [])
        if str(data_dir) not in dirs:
            dirs.append(str(data_dir))
        rule = "Read(//" + str(data_dir).replace("\\", "/").lstrip("/") + "/**)"
        allow = perm.setdefault("allow", [])
        if rule not in allow:
            allow.append(rule)
        tmp = sp.with_name("settings.json.tmp")
        tmp.write_text(_json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        import os as _os
        _os.replace(tmp, sp)
    except (ValueError, OSError) as e:      # broken settings.json: never overwrite it
        print("! ~/.claude/settings.json nicht angepasst: " + str(e)[:100])
    return p


def maybe_pointer(A, data_dir: Path, lang: str) -> None:
    if A.yes("claude_hinweis", "pointer", True):
        try:
            f = install_claude_pointer(Path(data_dir), lang)
            print("✓ " + ("Claude Code weiß jetzt, wo Mr. Mackey liegt (" if lang == "de" else "Claude Code now knows where Mr. Mackey is (") + str(f) + ")")
        except OSError as e:
            print("! " + str(e)[:120])


def check_claude(lang: str) -> bool:
    """Claude Code installed + logged in? (one tiny call)."""
    from . import ki
    de = lang == "de"
    if not ki.find_claude():
        print("✗ " + ("Claude Code fehlt. Installieren: https://claude.com/claude-code – danach 'claude' starten und anmelden."
                      if de else "Claude Code missing. Install: https://claude.com/claude-code – then run 'claude' and log in."))
        return False
    try:
        ki.call_claude("Antworte mit ok=true.", {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
                       Path.home(), model="haiku", timeout=180)
        print("✓ Claude Code " + ("angemeldet" if de else "logged in"))
        return True
    except ki.KIError as e:
        print(f"✗ Claude Code: {e.msg}")
        return False


CHANNEL_ALIAS = {"whatsapp": "whatsapp", "wa": "whatsapp",
                 "geraet": "geraet", "gerät": "geraet", "device": "geraet", "handy": "geraet", "phone": "geraet",
                 "computer": "geraet", "mac": "geraet", "pc": "geraet"}


def parse_channels(raw: str, de: bool = False) -> list[str]:
    """'WhatsApp, phone' → ['whatsapp', 'geraet']. Only channels the briefing can really deliver are kept; until 0.8.1
    the question offered mail, teams and calendar, which were stored and then silently ignored. Nothing usable →
    notice on this computer."""
    out, unknown = [], []
    for c in re.split(r"[\s,;/]+", (raw or "").strip().lower()):
        if not c:
            continue
        k = CHANNEL_ALIAS.get(c)
        if k is None:
            unknown.append(c)
        elif k not in out:
            out.append(k)
    if unknown:
        print("! " + ((", ".join(unknown) + ": gibt es noch nicht – übersprungen.") if de else
                      (", ".join(unknown) + ": not available yet – skipped.")))
    return out or ["geraet"]


def parse_languages(raw: str) -> list[str]:
    """'en, de' / 'de de' / 'DE' → ['en', 'de'] / ['de'] / ['de']. First = main language. Mac test 22.11.:
    'en, de' was stored as ONE language code → the app tried to translate the interface into 'en, de'."""
    codes = [c for c in re.split(r"[\s,;/]+", (raw or "").strip().lower()) if re.fullmatch(r"[a-z]{2,3}", c)]
    return list(dict.fromkeys(codes)) or ["en"]


def clean_path_input(raw: str) -> str:
    """A folder dragged into the macOS Terminal arrives as '/Users/x/Mobile\\ Documents/…' (escaped spaces) or quoted."""
    s = (raw or "").strip().strip("\"'").strip()
    if os.name != "nt":
        s = re.sub(r"\\(.)", r"\1", s)
    return s


def ask_data_dir(A, de: bool) -> Path:
    """Data folder: must be a FULL path. Mac test 22.11.: the answer 'icloud' was taken as a relative path → a new empty
    folder inside the program folder, a first run as main device started there. A folder that is not yet a SyllaAI folder
    is only created after a yes (typo in the path of an existing folder ≠ new user)."""
    fixed = not A.interactive or A.a.get("data_dir") is not None
    ex = default_data_dir()
    while True:
        raw = clean_path_input(A.ask("data_dir", "data_dir", str(ex)))
        p = Path(raw).expanduser()
        if not raw or not p.is_absolute():
            msg = (f"„{raw}“ ist kein vollständiger Pfad. Den ganzen Pfad angeben (beginnt mit {'C:' if os.name == 'nt' else '/ oder ~'}), "
                   f"z. B. {ex} – oder den Ordner ins Fenster ziehen." if de else
                   f"\"{raw}\" is not a full path. Give the whole path (starting with {'C:' if os.name == 'nt' else '/ or ~'}), "
                   f"e.g. {ex} – or drag the folder into this window.")
            if fixed:
                raise ValueError(msg)
            print("✗ " + msg)
            continue
        if fixed or (p / "_system" / "settings.json").is_file():
            return p
        if p.is_file():
            print("✗ " + ("Das ist eine Datei, kein Ordner." if de else "That is a file, not a folder."))
            continue
        print(("   Dort ist noch kein Mr.-Mackey-Datenordner. Ein NEUER Datenordner wird angelegt: " if de else
               "   There is no Mr. Mackey data folder there yet. A NEW data folder will be created: ") + str(p))
        print("   " + ("Hast du Mr. Mackey schon auf einem anderen Gerät? Dann stattdessen DESSEN Ordner angeben (z. B. in iCloud)."
                       if de else "Already using Mr. Mackey on another device? Then give THAT folder instead (e.g. in iCloud)."))
        if A.yes("_neu_ok", "new_ok", True):
            return p


def run(answers: dict | None = None, interactive: bool = True) -> dict:
    answers = answers or {}
    raw_lang = answers.get("language") or ((input("Language / Sprache (en/de/fr/es/…) [en]: ").strip() or "en") if interactive else "en")
    langs = parse_languages(raw_lang)
    lang = langs[0]
    A = Asker(lang, answers, interactive)
    t = A.t
    de = lang == "de"
    print(t["hello"])
    if len(langs) > 1:
        print("✓ " + (f"Hauptsprache {lang}, weitere: {', '.join(langs[1:])}" if de else f"Main language {lang}, more: {', '.join(langs[1:])}"))

    # 0 Ordner – existing folder = this is a second device of the same person -----------------
    data_dir = ask_data_dir(A, de)
    existing = (data_dir / "_system" / "settings.json").is_file()
    if existing:
        print("✓ " + ("Bestehender Mr.-Mackey-Datenordner gefunden (anderes Gerät)." if de else "Existing Mr. Mackey data folder found (other device)."))
        main_dev = A.yes("hauptgeraet", "main_device", True)
        if not main_dev:
            cfg = cfgmod.DeviceConfig(canvas_url="", token_file="", data_dir=str(data_dir), language=lang, extra={"rolle": "zweit"})
            cfgmod.save(cfg)
            maybe_pointer(A, data_dir, lang)
            print("✓ " + ("Zweitgerät eingerichtet: zeigt an, speichert Haken + Lernfortschritt. Canvas + KI laufen auf dem Hauptgerät."
                          if de else "Second device set up: shows data, saves ticks + learning progress. Canvas + AI run on the main device."))
            return {"config": cfg, "settings": None, "made": []}

    # 1 Technik ---------------------------------------------------------
    canvas_url = A.ask("canvas_url", "canvas_url", "https://lsb.instructure.com").rstrip("/")
    print(("   Token erstellen: " if de else "   Create a token: ") + f"{canvas_url}/profile/settings → „+ New Access Token“")
    tok_in = A.ask("token", "token_how", str(Path.home() / ".canvas_token")).strip()
    while not tok_in or (not Path(tok_in).expanduser().is_file() and len(tok_in) < 20):
        if not interactive:
            raise SystemExit(("Kein gültiges Canvas-Token angegeben." if de else "No valid Canvas token given."))
        tok_in = input(("Token fehlt oder zu kurz – bitte einfügen: " if de else "Token missing or too short – paste it: ")).strip()
    cfgmod.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if Path(tok_in).expanduser().is_file():
        token_file = str(Path(tok_in).expanduser())
    else:  # pasted token -> store on this device only
        token_file = str(cfgmod.CONFIG_DIR / "canvas_token")
        Path(token_file).write_text(tok_in.strip(), encoding="utf-8")
        try:
            os.chmod(token_file, 0o600)
        except OSError:
            pass
    token = Path(token_file).read_text(encoding="utf-8").strip()
    cv = Canvas(canvas_url, token)
    try:
        me = cv.get("users/self/profile")
    except CanvasError as e:
        raise SystemExit(f"{t['token_bad']}: {e}")
    print(f"✓ {t['token_ok']} {me.get('name') or me.get('short_name') or '–'}")

    # school tokens often expire after max. 30 days -> from now on SyllaAI renews its own token automatically
    try:
        from . import token_renew
        tmp_cfg = cfgmod.DeviceConfig(canvas_url=canvas_url, token_file=token_file)
        r = token_renew.renew_if_needed(tmp_cfg, force=not token_renew.status(tmp_cfg).get("expires_at"), log=lambda *a: None)
        if r.get("erneuert"):
            print("✓ " + ("Canvas-Token wird ab jetzt automatisch erneuert (gültig bis " if de else "Canvas token now renews automatically (valid until ") + r["gueltig_bis"] + ")")
    except Exception as e:
        print("! Token-Erneuerung nicht eingerichtet: " + str(e)[:120])
    claude_ok = check_claude(lang)
    if existing:      # joining device: shared settings/profile stay untouched, only this device's config
        cfg = cfgmod.DeviceConfig(canvas_url=canvas_url, token_file=token_file, data_dir=str(data_dir), language=lang,
                                  extra={"rolle": "auto"})
        cfgmod.save(cfg)
        maybe_pointer(A, data_dir, lang)
        print("✓ " + ("Gerät läuft mit: holt Canvas + KI, wenn das andere Gerät gerade nicht lief. Einstellungen bleiben wie sie sind."
                      if de else "Device takes part: fetches Canvas + AI when the other device did not run. Settings unchanged."))
        return {"config": cfg, "settings": None, "made": []}
    office = detect_office()
    print(("✓ " + t["office"]) if office else ("– " + t["office_no"]))
    chrome = A.yes("chrome", "chrome", True)
    obsidian = A.yes("obsidian", "obsidian", True)

    # 2 Freigaben -------------------------------------------------------
    print(t["rel_head"])
    if A.yes("releases_recommended", "rel_all", True):
        releases = {k: True for k in RELEASES}
    else:
        releases = {k: A.yes(f"rel_{k}", "rel_q", True) for k in RELEASES}

    # 3 Grundeinstellungen ----------------------------------------------
    ctx = detect_context(cv, canvas_url)
    print(f"✓ {t['detected']}: {ctx['university']} · {ctx['programme'] or '?'}{ctx['year'] or ''} · {ctx['active_courses']} Kurse/courses")
    # WhatsApp goes through Claude in Chrome: without it the default is the notice on this computer
    channels = parse_channels(A.ask("channels", "channels", "whatsapp" if chrome else ("geraet" if de else "device")), de)
    morning = A.ask("morning_free_day", "brief_morning", "09:00")
    evening = A.ask("evening_check", "brief_evening", "20:00")
    weekly = A.yes("weekly_monday", "brief_week", True)
    goals = A.ask("goals", "goals", "")
    own = A.ask("eigene_ordner", "own", "").strip().strip('"')
    own_dir = str(Path(own).expanduser()) if own and Path(own).expanduser().is_dir() else ""
    if own and not own_dir:
        print("! " + ("Ordner nicht gefunden – übersprungen (später: syllaai setup)" if de else "Folder not found – skipped (later: syllaai setup)"))
    extra = A.ask("sprachen", "langs", ",".join(langs[1:]) or ("en" if lang != "en" else ""))
    sprachen = list(dict.fromkeys([lang] + [x.strip().lower() for x in extra.split(",") if x.strip()]))
    briefing_lang = A.ask("briefing_sprache", "brief_lang", lang).strip().lower() or lang

    settings = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "language": lang,
        "sprachen": sprachen,
        "briefing_sprache": briefing_lang,
        "layer2": {"university": ctx["university"], "programme": ctx["programme"], "year": ctx["year"]},
        "technik": {"canvas_url": canvas_url, "chrome": chrome, "office_local": office, "obsidian": obsidian},
        "releases": releases,
        "rights": {"own_area_without_asking": True, "messages_to_others": "confirm"},
        "briefing": {"morning": "1h_before_first_class", "morning_free_day": morning,
                     "evening_check": evening, "evening_only_if_due": True,
                     "weekly_monday": weekly, "lead_times_days": [7, 3, 1]},
        "background_check": {"every_minutes": 60, "from": "08:00", "to": "22:00"},
        "channels": channels,
        "goals": goals or None,
    }

    # write ----------------------------------------------------------------
    store = Store(data_dir)
    made = store.init(lang)
    write_json(store.system("settings.json"), settings)
    rel_lbl = RELEASE_LABEL.get(lang, RELEASE_LABEL["en"])
    body = [f"# {'Profil – Einstellungen' if lang == 'de' else 'Profile – settings'} (A)", "",
            f"- {'Schicht 2' if lang == 'de' else 'Layer 2'}: **{ctx['university']} · {ctx['programme'] or '?'}{ctx['year'] or ''}**",
            f"- {'Sprache' if lang == 'de' else 'Language'}: {lang}",
            f"- Briefing: {'1 Std. vor 1. Veranstaltung' if lang == 'de' else '1 h before first class'} · {morning} · "
            f"{'Abend' if lang == 'de' else 'evening'} {evening} · {'Woche: Montag' if weekly else ''}",
            f"- {'Meldungen' if lang == 'de' else 'Notifications'}: {', '.join(channels)}",
            f"- {'Freigaben' if lang == 'de' else 'Permissions'}: " + ", ".join(rel_lbl[k] + (" ✓" if v else " ✗") for k, v in releases.items()),
            f"- {'Ziele' if lang == 'de' else 'Goals'}: {goals or '–'}"]
    write_md(store.student("profil.md"), {"schicht": 4, "block": "A", "art": "selbst angegeben",
                                          "stand": datetime.now().date().isoformat()}, "\n".join(body))
    cfg = cfgmod.DeviceConfig(canvas_url=canvas_url, token_file=token_file, data_dir=str(data_dir), language=lang,
                              extra={"rolle": "haupt", **({"eigene_ordner": own_dir} if own_dir else {})})
    cfgmod.save(cfg)
    print(f"✓ {t['done']} {data_dir}")
    maybe_pointer(A, data_dir, lang)
    if not claude_ok:
        print("! " + ("Ohne Claude Code laufen Abruf und Dashboard, aber nichts wird verstanden (Regeln, Lernkarten, Projekte)."
                      if de else "Without Claude Code, fetching and the dashboard work, but nothing gets understood (rules, cards, projects)."))
    return {"config": cfg, "settings": settings, "made": [str(m) for m in made]}
