"""Etappe 7 – Briefing (architecture 09_Ablauf, decided 22.11.).

Daily (morning):  Heute (classes: time · course · room) · Zu tun (concrete action + deadline) · Morgen only if critical
                  · Lernen (distance to next exam + readiness % + hint) · Neu / Rückfragen (maintenance)
Monday:           + Woche (deadlines, exams of the week) + Lage (absence, grades) – compact
Built from the data the software already has – no AI call. Items marked ✓/✕ (4_student/erledigt.json) are skipped.
Output: briefings/JJJJ-MM-TT.md (archive) + _system/briefing.json (text for the delivery channel, e.g. WhatsApp).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from . import lernen
from .storage import Store, read_json, write_json, write_md

SHORT = {"Critical Thinking / Problem solving": "CT", "Writing and Persuasion": "W&P", "Organization and Behavior": "OB",
         "Social Psychology": "SP", "Management Fundamentals": "MF", "Microeconomics": "Micro", "IT Skills for Business": "IT"}
WD = {"de": ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"], "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]}


def num(v: float, de: bool) -> str:
    s = f"{v:.1f}"
    return s.replace(".", ",") if de else s


def short(name: str) -> str:
    return SHORT.get(name) or "".join(w[0] for w in re.findall(r"[A-Za-zÄÖÜäöü]+", name)[:4]).upper()


def _dt(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()


def readiness(ls: dict, prog: dict) -> float:
    cards = [k for ch in ls["kapitel"] for k in ch.get("karten", [])]
    if not cards:
        return 0.0
    return sum(min((prog["karten"].get(k["id"]) or {}).get("box", 0), 4) / 4 for k in cards) / len(cards)


LSB_SCALE = ((18, "Excellent"), (16, "Very good"), (14, "Good"), (12, "Fairly good"), (10, "Fair"), (0, "Fail"))


def grades(store: Store) -> list[dict]:
    """Graded submissions from the feedback crawl (_system/raw/<cid>/feedback.json) – no extra Canvas requests."""
    out = []
    for cid, c in (store.state().get("courses") or {}).items():
        for r in read_json(store.raw(str(cid), "feedback.json"), []) or []:
            if not isinstance(r, dict) or r.get("punkte") is None or not r.get("aufgabe_id"):
                continue
            if not r.get("von") and not r["punkte"]:      # 0 of 0 points: completion marker, not a grade
                continue
            out.append({"key": f"{r['aufgabe_id']}:{r['punkte']}", "kurs": c.get("name", ""), "aufgabe": r.get("aufgabe") or "",
                        "punkte": r["punkte"], "von": r.get("von")})
    return out


def _g(v: float, de: bool) -> str:
    s = f"{v:g}"                                      # grades exactly: 14.75 stays 14,75, 8.0 becomes 8
    return s.replace(".", ",") if de else s


def grade_text(g: dict, de: bool) -> str:
    p, von = g["punkte"], g.get("von")
    if von:                                           # Canvas knows the maximum
        return f"{_g(p, de)} / {_g(von, de)}"
    if 0 <= p <= 20:                                  # external tools (New Quizzes) report 0 points – LSB scale 0–20
        label = next(lbl for lim, lbl in LSB_SCALE if p >= lim)
        return f"{_g(p, de)} / 20 ({label})"
    return _g(p, de)


def build(store: Store, today: date | None = None, weekly: bool | None = None, save: bool = True) -> dict:
    today = today or date.today()
    lage = read_json(store.system("lage.json"), {}) or {}
    settings = read_json(store.system("settings.json"), {}) or {}
    blang = settings.get("briefing_sprache") or settings.get("language", "de")
    lang = "de" if blang == "de" else "en"            # other languages: English text, translated before sending
    de = lang == "de"
    done = read_json(store.student("erledigt.json"), {}) or {}
    weekly = today.weekday() == 0 if weekly is None else weekly
    wd = WD[lang]
    tomorrow = today + timedelta(days=1)
    L: list[str] = [f"*Mr. Mackey · {wd[today.weekday()]} {today:%d.%m.}*"]

    # Heute ---------------------------------------------------------------------------------------
    todays = []
    for c in lage.get("courses", []):
        for s in c.get("sessions", []):
            d = _dt(s["start"])
            if d.date() == today:
                todays.append((d, f"{d:%H:%M} {short(c['name'])}" + (f" · {s['room']}" if s.get("room") else "")
                               + (" (freiwillig)" if s.get("optional") and de else " (optional)" if s.get("optional") else "")))
    L += ["", "📅 *Heute*" if de else "📅 *Today*"] + ([f"• {t}" for _, t in sorted(todays)] or ["• keine Kurse" if de else "• no classes"])

    # Zu tun --------------------------------------------------------------------------------------
    open_tasks = [t for t in lage.get("tasks", []) if not done.get(f"task:{t['id']}")]
    soon = [t for t in open_tasks if t.get("due") and _dt(t["due"]).date() <= today + timedelta(days=7)]
    miss = [t for t in open_tasks if t.get("missing")]
    cut = lambda s: s if len(s) <= 90 else s[:88].rsplit(" ", 1)[0] + " …"
    todo = [f"• {short(t['course'])}: {cut(t['action'])} → {wd[_dt(t['due']).weekday()]} {_dt(t['due']):%d.%m. %H:%M}" for t in soon if not t.get("missing")]
    todo += [f"• ⚠️ {short(t['course'])}: {t['action']}" for t in miss]
    L += ["", "✅ *Zu tun*" if de else "✅ *To do*"] + (todo or ["• nichts in den nächsten 7 Tagen" if de else "• nothing in the next 7 days"])

    # Morgen – only if critical ---------------------------------------------------------------------
    crit = []
    for c in lage.get("courses", []):
        nc = c.get("next_class")
        if nc and _dt(nc["start"]).date() == tomorrow and c.get("absence_status") in ("grenze", "ueber") \
                and not done.get(f"w:absence:{c['name']}::{c.get('absence_pct')}"):
            at = c.get("absence_status") == "grenze"   # at the limit: no free day left · above: consequences already apply
            crit.append(f"• {short(c['name'])} {_dt(nc['start']):%H:%M}: " + (
                ("kein Fehltag mehr frei – hingehen, pünktlich sein" if at else "Fehlzeit über der Grenze – hingehen, pünktlich sein") if de else
                ("no absence left – attend, be on time" if at else "absence above the limit – attend, be on time")))
    crit += [f"• {short(t['course'])}: {t['action']} " + ("bis morgen" if de else "due tomorrow") for t in open_tasks
             if t.get("due") and _dt(t["due"]).date() == tomorrow]
    if crit:
        L += ["", "⏰ *Morgen*" if de else "⏰ *Tomorrow*"] + crit

    # Bald: dated notices from messages (registrations, Erasmus events, Paper Show …) within 3 days ----
    bald = []
    for h in (read_json(store.system("hinweise.json"), {}) or {}).get("liste", []):
        if h["art"] in ("aufgabe", "info") and h.get("datum"):
            dd = date.fromisoformat(h["datum"])
            course = next((c["name"] for c in lage.get("courses", []) if c["id"] == h.get("course_id")), "")
            if today <= dd <= today + timedelta(days=3) and not done.get(f"w:hinweis:{course}:{h['text']}"):
                bald.append(f"• {wd[dd.weekday()]} {dd:%d.%m.}: " + (h["text"] if de else h.get("text_en") or h["text"]))
    if bald:
        L += ["", "⏳ *Bald*" if de else "⏳ *Coming up*"] + bald[:5]

    # Lernen ----------------------------------------------------------------------------------------
    prog = lernen.progress(store)
    lern = lernen.load_all(store)
    lrows = []
    for e in sorted((x for x in lage.get("exams", []) if x.get("datum") and date.fromisoformat(x["datum"]) >= today), key=lambda x: x["datum"]):
        if any(r.startswith(short(e["course"]) + ":") for r in lrows):
            continue
        days = (date.fromisoformat(e["datum"]) - today).days
        ls = lern.get(e["course_id"])
        dist = (f"ca. {days} Tagen" if e.get("ungefaehr") else f"{days} Tagen") if de else (f"~{days} days" if e.get("ungefaehr") else f"{days} days")
        if ls:
            r = readiness(ls, prog)
            hint = ("läuft gut" if r >= .6 else "dranbleiben" if r >= .3 else "jetzt anfangen" if days <= 42 else "langsam anfangen") if de else \
                   ("going well" if r >= .6 else "keep going" if r >= .3 else "start now" if days <= 42 else "start slowly")
            lrows.append(f"{short(e['course'])}: {e['art']} in {dist} · {'Bereitschaft' if de else 'readiness'} {round(r * 100)} % – {hint}")
        else:
            lrows.append(f"{short(e['course'])}: {e['art']} in {dist}")
    if lrows:
        L += ["", "📚 *Lernen*" if de else "📚 *Learning*"] + [f"• {r}" for r in lrows[:6]]

    # Woche + Lage (Monday) ---------------------------------------------------------------------------
    if weekly:
        we = today + timedelta(days=6)
        wk = [t for t in open_tasks if t.get("due") and today <= _dt(t["due"]).date() <= we]
        ex = [e for e in lage.get("exams", []) if e.get("datum") and today <= date.fromisoformat(e["datum"]) <= we and not e.get("ungefaehr")]
        L += ["", "🗓 *Woche*" if de else "🗓 *Week*", f"• {len(wk)} " + ("Fristen" if de else "deadlines") + f", {len(ex)} " + ("Prüfungen" if de else "exams")]
        L += [f"• {short(e['course'])} {e['art']} {wd[date.fromisoformat(e['datum']).weekday()]} {date.fromisoformat(e['datum']):%d.%m.}" for e in ex]
        hot = [c for c in lage.get("courses", []) if c.get("absence_status") in ("grenze", "ueber")]
        L += ["", "📊 *Lage*" if de else "📊 *Status*"]
        lvl = {"grenze": (" – an der Grenze, kein Fehltag mehr frei", " – at the limit, no absence left"),
               "ueber": (" – über der Grenze", " – above the limit")}
        mild = (" – nur wegen entschuldigter Fehltage über 15 %, Dozent entscheidet", " – above 15 % only because of excused days, the professor decides")
        L += [f"• {short(c['name'])}: {num(c['absence_pct'], de)} % " + ("Fehlzeit" if de else "absence")
              + ((mild if (c.get("fehlzeit") or {}).get("mild") else lvl[c["absence_status"]])[0 if de else 1])
              for c in sorted(hot, key=lambda c: c["absence_status"] != "ueber")] or ["• Fehlzeiten im grünen Bereich" if de else "• absences in the green"]

    # Wochenrückblick (Monday): what was done, what was practised, what stayed open ------------------------
    if weekly:
        since = (today - timedelta(days=7)).isoformat()
        did = [v.get("text", k) for k, v in done.items() if v.get("status") == "erledigt" and (v.get("zeit") or "") >= since]
        practised = sorted({ch["titel"][0] for ls in lern.values() for ch in ls["kapitel"]
                            if any((prog["karten"].get(k["id"]) or {}).get("zuletzt", "") >= since for k in ch.get("karten", []))})
        left = [t for t in open_tasks if t.get("due") and _dt(t["due"]).date() < today and not t.get("missing")]
        L += ["", "🔙 *Letzte Woche*" if de else "🔙 *Last week*"]
        L += [("• erledigt: " if de else "• done: ") + (", ".join(x.split(" · ")[-1][:40] for x in did[:5]) + (" …" if len(did) > 5 else "") if did else "–")]
        L += [("• geübt: " if de else "• practised: ") + (", ".join(practised[:4]) + (" …" if len(practised) > 4 else "") if practised else ("nichts" if de else "nothing"))]
        if left:
            L += [("• liegen geblieben: " if de else "• left open: ") + ", ".join(f"{short(t['course'])} {t['action'][:30]}" for t in left[:3])]

    # Neu + Rückfragen (maintenance) -------------------------------------------------------------------
    snap_p = store.system("briefing_stand.json")
    snap = read_json(snap_p, {}) or {}
    st = store.state()
    cur = {"tasks": sorted(str(t["id"]) for t in lage.get("tasks", [])), "files": sorted((st.get("files_seen") or {}).keys()),
           "kapitel": sorted(ch["id"] for ls in lern.values() for ch in ls["kapitel"]),
           "kurse": sorted((st.get("courses") or {}).keys()),
           "hinweise": sorted(f"{h['quelle']}|{h['art']}|{h['text']}" for h in (read_json(store.system("hinweise.json"), {}) or {}).get("liste", [])),
           "noten": sorted(g["key"] for g in grades(store))}
    if snap and "noten" in snap:               # new grades (issue #18); a stand from before the feature = all known
        new_g = [g for g in grades(store) if g["key"] not in set(snap["noten"])]
        if new_g:
            L += ["", "📝 *Neue Noten*" if de else "📝 *New grades*"] + \
                 [f"• {short(g['kurs'])} {g['aufgabe']}: {grade_text(g, de)}" for g in new_g[:5]]
    neu = []
    if snap:
        for key, label in (("kurse", ("neue Kurse", "new courses")), ("tasks", ("neue Aufgaben", "new assignments")),
                           ("files", ("neue Dateien", "new files")), ("kapitel", ("neue Lernkapitel", "new study chapters"))):
            n = len(set(cur[key]) - set(snap.get(key, [])))
            if n:
                neu.append(f"{n} {label[0 if de else 1]}")
    if snap:                                   # new notices from messages – the text itself, not just a count
        known = set(snap.get("hinweise", []))
        for h in (read_json(store.system("hinweise.json"), {}) or {}).get("liste", []):
            if f"{h['quelle']}|{h['art']}|{h['text']}" not in known and h["art"] != "pruefungsformat":
                neu.append(h["text"] if de else h.get("text_en") or h["text"])
    ask = []
    from . import projekte
    for p in projekte.laden(store)["projekte"]:
        try:
            close = (_dt(p["frist"]).date() - today).days <= 30
        except (KeyError, ValueError):
            close = False
        unk = [u for u in projekte.offene_fragen(p, done) if u.lower() != "team"]
        if close and unk:
            ttl = p["titel"] if p["titel"].startswith(short_course(lage, p)) else f"{short_course(lage, p)} {p['titel']}"
            ask.append(f"{ttl} – " + ("offen: " if de else "open: ") + "; ".join(unk) + (" → weißt du es?" if de else " → do you know?"))
    try:
        from . import ki
        ks = ki.status(store)
        if not ks.get("claude"):
            ask.append("Claude Code nicht gefunden – KI-Schritte ruhen" if de else "Claude Code not found – AI steps paused")
        for f in ks.get("fehlgeschlagen", [])[:3]:
            ask.append(f"KI: {f['titel']} – {f.get('art')}")
    except Exception:
        pass
    e = lage.get("einrichtung") or {}
    if e and not e.get("fertig") and e.get("grund") in ("nicht_installiert", "nicht_angemeldet"):
        from . import einrichtung              # nothing gets read until the user acts – say it every day
        ask.insert(0, einrichtung.satz(e, de))
    if weekly:                                 # gaps that stay: once a week is enough, and never one the user ticked off
        ask += [(c["text"] if de else c["text_en"]) for c in (lage.get("selbstcheck") or []) if not done.get(c["key"])][:3]
    if neu or ask:
        counts = [n for n in neu if n[:1].isdigit()]
        texts = [n for n in neu if not n[:1].isdigit()]
        L += ["", "🔄 *Neu & Rückfragen*" if de else "🔄 *New & questions*"] + ([f"• " + ", ".join(counts)] if counts else [])             + [f"• {x}" for x in texts[:5]] + [f"• {a}" for a in ask[:4]]

    try:                                               # cloud folder: many conflict copies today / sync jam
        from .storage import konflikte_heute, sturm, WARN_TAG
        stau, nk = sturm(store.root), konflikte_heute(store.root)
        if stau or nk > WARN_TAG:
            L += ["", "⚠️ *Cloud-Ordner*" if de else "⚠️ *Cloud folder*",
                  (f"• {stau['offen']} Doppel-Dateien offen – Mr. Mackey pausiert, bis der Abgleich wieder läuft" if de else
                   f"• {stau['offen']} duplicate files open – Mr. Mackey pauses until syncing works again") if stau else
                  (f"• heute {nk} Doppel-Dateien (normal höchstens {WARN_TAG}) – laufen zwei Rechner oder hakt iCloud?" if de else
                   f"• {nk} duplicate files today (normal: at most {WARN_TAG}) – two computers running, or is syncing stuck?")]
    except OSError:
        pass
    text = "\n".join(L)
    out = {"datum": today.isoformat(), "woche": weekly, "text": text, "erstellt": datetime.now().isoformat(timespec="seconds"),
           "gesendet": None}
    old = read_json(store.system("briefing.json"), {}) or {}
    if old.get("datum") == out["datum"] and old.get("gesendet"):
        out["gesendet"] = old["gesendet"]              # keep the delivery mark of today
    out["_stand"] = cur                                # becomes the new "known" state only when delivered
    if not save:                                       # preview (evening check) – touches nothing
        return out
    write_json(store.system("briefing.json"), out)
    write_md(store.root / "briefings" / f"{today.isoformat()}.md", {"art": "Briefing", "datum": today.isoformat(), "woche": weekly}, text)
    return out


def mark_sent(store: Store, channel: str) -> None:
    """After delivery: remember what the user has been told (base for 'Neu seit dem letzten Briefing')."""
    b = read_json(store.system("briefing.json"), {}) or {}
    b["gesendet"] = {"zeit": datetime.now().isoformat(timespec="seconds"), "kanal": channel}
    if b.get("_stand"):
        write_json(store.system("briefing_stand.json"), b["_stand"])
    write_json(store.system("briefing.json"), b)


def short_course(lage: dict, p: dict) -> str:
    c = next((c for c in lage.get("courses", []) if c["id"] == p.get("course_id")), None)
    return short(c["name"]) if c else ""


# ---------- delivery ---------------------------------------------------------------------------

LATE_UNTIL = "18:00"      # missed the normal window (all devices off)? send a late briefing until then


def _window(store: Store, now: datetime) -> tuple[datetime, datetime]:
    """Normal send window: from 60 min before 'first class − 1 h' (free day: settings time, default 09:00) until +4 h."""
    lage = read_json(store.system("lage.json"), {}) or {}
    settings = read_json(store.system("settings.json"), {}) or {}
    starts = sorted(_dt(s["start"]) for c in lage.get("courses", []) for s in c.get("sessions", [])
                    if _dt(s["start"]).date() == now.date() and not s.get("optional"))
    if starts:
        target = starts[0] - timedelta(hours=1)
    else:
        hh, mm = (settings.get("briefing", {}).get("morning_free_day") or "09:00").split(":")
        target = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
    return target - timedelta(minutes=60), target + timedelta(hours=4)


def _late_until(store: Store, now: datetime) -> datetime:
    settings = read_json(store.system("settings.json"), {}) or {}
    hh, mm = (settings.get("briefing", {}).get("late_until") or LATE_UNTIL).split(":")
    return now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)


def is_late(store: Store, now: datetime | None = None) -> bool:
    now = now or datetime.now().astimezone()
    return now > _window(store, now)[1]


def due_now(store: Store, now: datetime | None = None) -> bool:
    """Morning briefing, once per day: in the normal window, or – if every device was off then – late until 18:00."""
    now = now or datetime.now().astimezone()
    b = read_json(store.system("briefing.json"), {}) or {}
    if b.get("datum") == now.date().isoformat() and b.get("gesendet"):
        return False
    start, end = _window(store, now)
    return start <= now <= end or end < now <= _late_until(store, now)


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]


def _this_os() -> str:
    import sys
    return "macOS" if sys.platform == "darwin" else "Windows" if sys.platform.startswith("win") else "Linux"


def wa_grund(grund, hinweis) -> str:
    """Why WhatsApp did not send: 'login' (QR code), 'browser' (no clear Chrome browser) or 'sonst'.
    The dashboard picks its advice from this – 'scan the QR code' is only right for 'login'."""
    if grund in ("login", "browser"):
        return grund
    h = (hinweis or "").lower()
    if "browser" in h and any(w in h for w in ("verbunden", "connected", "ausgewählt", "selected")):
        return "browser"
    if any(w in h for w in ("qr", "nicht angemeldet", "not logged in", "abgemeldet")):
        return "login"
    return "sonst"


def deliver_whatsapp(store: Store, text: str) -> dict:
    """Send the briefing to the user's OWN WhatsApp chat ('message yourself') via Claude in Chrome.
    Only the self-chat – never anyone else. The text is PASTED from the clipboard (typing/script insertion
    lost line breaks and duplicated text, issue #12) and read back before sending (issue #1)."""
    from . import clipboard, ki
    if not clipboard.available():
        return {"ok": False, "hinweis": "Zwischenablage auf diesem System nicht unterstützt – nichts gesendet"}
    lines = _lines(text)
    if not lines:
        return {"ok": False, "hinweis": "leerer Text – nichts gesendet"}
    first, last = lines[0], lines[-1]
    paste, sel = clipboard.paste_key(), clipboard.select_all_key()
    saved = clipboard.get_text()
    if not clipboard.set_text(text):
        return {"ok": False, "hinweis": "Text konnte nicht in die Zwischenablage gelegt werden – nichts gesendet"}
    prompt = f"""Sende eine bereits vorbereitete Nachricht in WhatsApp Web an MICH SELBST – nur an den eigenen Chat
(markiert mit „(Du)“/„(du)“/„(You)“ bzw. „Nachricht an dich selbst“/„Message yourself“). NIEMALS an einen anderen Chat.
Die Nachricht liegt schon in der Zwischenablage. Tippe sie NICHT und füge sie NICHT per Skript ein – nur einfügen mit {paste}.

Ablauf, Schritt für Schritt:
0. Sind mehrere Chrome-Browser verbunden und keiner ist ausgewählt: Der Nutzer hat festgelegt, dass immer der
   Browser auf DIESEM Computer ({_this_os()}) gilt – nur dort liegt die Zwischenablage. Liste die verbundenen Browser auf
   und wähle den, der auf diesem Computer läuft (onThisComputer; sonst der einzige mit Betriebssystem {_this_os()}).
   Kein oder mehr als ein passender Browser? → NICHTS senden, gesendet=false, grund="browser". Nie einen anderen wählen.
1. Öffne in Chrome einen neuen Tab https://web.whatsapp.com und warte, bis er geladen ist.
   Nicht angemeldet (QR-Code)? → NICHTS senden, gesendet=false, grund="login".
2. Öffne den eigenen Chat. Prüfe den Titel oben im Chat: er muss der eigene Chat sein. Nicht eindeutig? → abbrechen.
3. Steht im Eingabefeld schon Text: Feld anklicken, {sel}, Backspace. Prüfe, dass es leer ist; sonst abbrechen.
4. Ins Eingabefeld klicken und {paste} drücken.
5. Lies den Text im Eingabefeld zurück und prüfe ALLES:
   - er beginnt mit: {first}
   - er endet mit: {last}
   - die erste Zeile kommt GENAU EINMAL vor (kein doppelter Text)
   - er hat mehrere Zeilen (ca. {len(lines)} nicht-leere Zeilen), also Zeilenumbrüche
6. Prüfe nochmal den Chat-Titel (immer noch der eigene Chat?).
7. Nur wenn 5 und 6 stimmen: einmal Enter. Danach prüfen, dass die letzte Nachricht im Chat mit „{first}“ beginnt.
8. Stimmt irgendetwas nicht: KEIN Enter. Feld anklicken, {sel}, Backspace, prüfen dass es leer ist,
   gesendet=false und im hinweis genau beschreiben, was nicht stimmte.
9. Tab schließen.
Gib zurück: gesendet, hinweis, chat_titel (wie oben angezeigt), feld_leer (true, wenn das Eingabefeld am Ende leer ist),
grund (nur wenn nicht gesendet: "login" = nicht angemeldet, "browser" = kein eindeutiger Browser, sonst "sonst")."""
    schema = {"type": "object", "required": ["gesendet", "hinweis"], "properties": {
        "gesendet": {"type": "boolean"}, "hinweis": {"type": "string"}, "grund": {"type": "string"},
        "chat_titel": {"type": "string"}, "feld_leer": {"type": "boolean"}}}
    try:
        ki.chrome_bereit(read_json(store.system("settings.json"), {}) or {}, log=lambda *a: None)      # closed Chrome = no briefing
        out, meta = ki.call_claude(prompt, schema, store.root, tools="", chrome=True, timeout=600)
        return {"ok": bool(out.get("gesendet")), "hinweis": out.get("hinweis"),
                "grund": None if out.get("gesendet") else wa_grund(out.get("grund"), out.get("hinweis")),
                "chat_titel": out.get("chat_titel"), "feld_leer": out.get("feld_leer"), **meta}
    except ki.KIError as e:
        return {"ok": False, "hinweis": f"{e.kind}: {e.msg}"}
    finally:
        if saved is not None:
            clipboard.set_text(saved)          # give the user their clipboard back


def run_if_due(store: Store, log=print) -> dict | None:
    settings = read_json(store.system("settings.json"), {}) or {}
    if not due_now(store):
        return None
    b = build(store)
    text = b["text"]
    if is_late(store):                                   # every device was off during the normal window
        head, _, rest = text.partition("\n")
        text = head + "\n_⏰ verspätet – deine Geräte waren zur Briefing-Zeit aus_\n" + rest
    res = deliver(store, translate_if_needed(store, text), log=log)
    if res["ok"]:
        mark_sent(store, res["kanal"])
    else:
        log("  Briefing nicht gesendet (kein Kanal erreichbar)")
    return res


# ---------- evening check + instant notifications (only what would be too late for the next briefing) ----------

def _sent_log(store: Store) -> dict:
    return read_json(store.system("meldungen.json"), {}) or {}


def urgent_items(store: Store, now: datetime | None = None) -> list[tuple[str, str]]:
    """[(key, text)] – open deadlines within the next 6 h (not ✓/✕, not already notified)."""
    now = now or datetime.now().astimezone()
    lage = read_json(store.system("lage.json"), {}) or {}
    done = read_json(store.student("erledigt.json"), {}) or {}
    sent = _sent_log(store)
    out = []
    for t in lage.get("tasks", []):
        if not t.get("due") or t.get("missing") or done.get(f"task:{t['id']}"):
            continue
        due = _dt(t["due"])
        key = f"frist6h:{t['id']}:{t['due'][:16]}"
        if now <= due <= now + timedelta(hours=6) and key not in sent:
            out.append((key, f"⚠️ *{short(t['course'])}*: {t['action']} – bis {due:%H:%M}"))
    return out


def evening_text(store: Store, now: datetime | None = None) -> str | None:
    """20:00 check – only if something critical is tomorrow (same rule as 'Morgen' in the briefing)."""
    now = now or datetime.now().astimezone()
    b = build(store, today=now.date() + timedelta(days=1), weekly=False, save=False)
    lines = b["text"].split("\n")
    if "⏰ *Morgen*" not in lines and "⏰ *Tomorrow*" not in lines:
        return None
    i = next(k for k, l in enumerate(lines) if l.startswith("⏰"))
    block = [l for l in lines[i + 1:] if l.startswith("•")]
    if not block:
        return None
    return "*Mr. Mackey · Abend*\n\n" + "\n".join(block)


def run_notifications(store: Store, log=print, now: datetime | None = None) -> dict:
    now = now or datetime.now().astimezone()
    settings = read_json(store.system("settings.json"), {}) or {}
    sent = _sent_log(store)
    msgs: list[tuple[str, str]] = urgent_items(store, now)
    ev_key = f"abend:{now.date().isoformat()}"
    ev_time = (settings.get("briefing") or {}).get("evening_check", "20:00")
    hh, mm = (int(x) for x in ev_time.split(":"))
    if now.hour * 60 + now.minute >= hh * 60 + mm and ev_key not in sent:
        txt = evening_text(store, now)
        if txt:
            msgs.append((ev_key, txt))
        else:
            sent[ev_key] = {"zeit": now.isoformat(timespec="seconds"), "nichts": True}   # checked, nothing critical
    res = {"ok": True, "gesendet": 0}
    for key, text in msgs:
        r = deliver(store, translate_if_needed(store, text), log=log)
        if r["ok"]:
            sent[key] = {"zeit": now.isoformat(timespec="seconds")}
            res["gesendet"] += 1
        else:
            res = {"ok": False, "hinweis": r.get("hinweis"), "gesendet": res["gesendet"]}
            log(f"  Meldung nicht gesendet: {r.get('hinweis')}")
            break
    write_json(store.system("meldungen.json"), sent)
    return res


# ---------- channels: preference order, fallback, visible problems -----------------------------------------

def notify_local(title: str, text: str) -> bool:
    """System notification on this device (no extra software)."""
    import subprocess, sys
    t = text if len(text) < 240 else text[:237] + "…"
    try:
        if sys.platform == "darwin":
            esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(["osascript", "-e", f'display notification "{esc(t)}" with title "{esc(title)}"'], timeout=20, check=True)
            return True
        if sys.platform.startswith("win"):
            ps = ("Add-Type -AssemblyName System.Windows.Forms; $n = New-Object System.Windows.Forms.NotifyIcon; "
                  "$n.Icon = [System.Drawing.SystemIcons]::Information; "
                  "try { if (Test-Path $env:SY_I) { $n.Icon = New-Object System.Drawing.Icon $env:SY_I } } catch { } "
                  "$n.Visible = $true; "
                  "$n.ShowBalloonTip(10000, $env:SY_T, $env:SY_X, 'Info'); Start-Sleep -Seconds 11; $n.Dispose()")
            import os
            from . import symbole
            env = dict(os.environ, SY_T=title, SY_X=t, SY_I=str(symbole.icon_file("icon.ico")))
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps], env=env)
            return True
    except Exception:
        return False
    return False


def translate_if_needed(store: Store, text: str) -> str:
    """Briefing language other than de/en: Claude translates the English text (keeps *bold*, emojis, bullets)."""
    settings = read_json(store.system("settings.json"), {}) or {}
    blang = settings.get("briefing_sprache") or settings.get("language", "de")
    if blang in ("de", "en"):
        return text
    try:
        from . import ki
        out, _ = ki.call_claude(f"Übersetze diese WhatsApp-Nachricht ins {ki.LANG_NAME.get(blang, blang)} (Code {blang}). "
                                "Formatierung (*fett*, Emojis, •, Zeilen) genau beibehalten, Kursnamen nicht übersetzen.\n\n" + text,
                                {"type": "object", "required": ["text"], "properties": {"text": {"type": "string"}}},
                                store.root, tools="", timeout=300)
        return out.get("text") or text
    except Exception:
        return text                                     # rather English than nothing


def deliver(store: Store, text: str, log=print) -> dict:
    """Try the user's channels in order (settings.channels). Problems are recorded for the dashboard."""
    settings = read_json(store.system("settings.json"), {}) or {}
    channels = [c for c in (settings.get("channels") or ["whatsapp"]) if c in ("whatsapp", "geraet", "handy", "mail")]
    stat_p = store.system("kanal_status.json")
    stat = read_json(stat_p, {}) or {}
    res = {"ok": False, "kanal": None}
    for ch in channels + ["geraet"]:          # device notification as last resort
        if ch == "whatsapp":
            r = deliver_whatsapp(store, text)
            stat["whatsapp"] = {"ok": r["ok"], "zeit": datetime.now().isoformat(timespec="seconds"), "hinweis": r.get("hinweis")}
            if not r["ok"]:
                stat["whatsapp"]["grund"] = r.get("grund") or wa_grund(None, r.get("hinweis"))
            if r["ok"]:
                res = {"ok": True, "kanal": "whatsapp"}
                break
            log(f"  WhatsApp nicht möglich: {r.get('hinweis')}")
        elif ch in ("geraet", "handy"):
            if notify_local("Mr. Mackey", text.replace("*", "")):
                res = {"ok": True, "kanal": "geraet"}
                break
    write_json(stat_p, stat)
    return res
