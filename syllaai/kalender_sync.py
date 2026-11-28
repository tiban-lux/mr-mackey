"""Exams into the student's own Canvas calendar (personal events, official Canvas API).

Exams are only in the syllabus (not in Canvas) -> SyllaAI creates personal events "📝 MF Final" etc.
- only exams with an exact date (approximate "ca." exam weeks are skipped until the date is known)
- date changes -> event updated; exam gone -> event deleted (only events SyllaAI created, tracked by id)
- assignments are already in the Canvas calendar -> never duplicated
Requires the release "write_calendar" (asked in setup).
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta

from .storage import Store, read_json, write_json

TZ_HINT = "Europe/Luxembourg"


def _events(lage: dict) -> dict:
    out = {}
    for e in lage.get("exams", []):
        if not e.get("datum") or e.get("ungefaehr"):
            continue
        key = f"{e['course_id']}:{e['art']}"
        start, end, all_day = None, None, True
        m = re.match(r"\s*(\d{1,2})[:.](\d{2})\s*[–-]\s*(\d{1,2})[:.](\d{2})", e.get("zeit") or "")
        if m:
            d = date.fromisoformat(e["datum"])
            start = datetime(d.year, d.month, d.day, int(m.group(1)), int(m.group(2))).isoformat()
            end = datetime(d.year, d.month, d.day, int(m.group(3)), int(m.group(4))).isoformat()
            all_day = False
        out[key] = {"title": f"📝 {e['course']}: {e['art']}", "datum": e["datum"], "start": start, "end": end, "all_day": all_day,
                    "description": f"{e.get('format') or ''}\n{('Stoff: ' + e['stoff']) if e.get('stoff') else ''}\n(von Mr. Mackey eingetragen)".strip()}
    return out


def _note_events(store: Store) -> dict:
    """Dated notices from messages (Paper Show, finals registration, team meetings, moved sessions …) as all-day events."""
    out = {}
    icon = {"aufgabe": "✏️", "info": "ℹ️"}      # moved/cancelled sessions: already in the Canvas calendar -> no duplicates
    for h in (read_json(store.system("hinweise.json"), {}) or {}).get("liste", []):
        if h["art"] in icon and h.get("datum"):
            key = "h:" + hashlib.sha1((h["quelle"] + h["art"] + h["text"]).encode("utf-8")).hexdigest()[:12]   # stable across runs
            out[key] = {"title": f"{icon[h['art']]} {h['text'][:90]}", "datum": h["datum"], "start": None, "end": None,
                        "all_day": True, "description": f"{h['text']}\nQuelle: {h.get('quelle', '')}\n(von Mr. Mackey eingetragen)"}
    return out


def run(store: Store, cv, log=print) -> dict:
    settings = read_json(store.system("settings.json"), {}) or {}
    if (settings.get("releases") or {}).get("write_calendar") is False:
        return {"aus": True}
    lage = read_json(store.system("lage.json"), {}) or {}
    want = _events(lage)            # lage only holds upcoming exams
    want.update({k: v for k, v in _note_events(store).items() if v["datum"] >= date.today().isoformat()})
    sp = store.system("kalender_sync.json")
    have = read_json(sp, {}) or {}
    me = have.get("_user") or (cv.get("users/self") or {}).get("id")
    have["_user"] = me
    rep = {"neu": 0, "geaendert": 0, "geloescht": 0, "fehler": []}

    def params(v):
        p = {"calendar_event[context_code]": f"user_{me}", "calendar_event[title]": v["title"],
             "calendar_event[description]": v["description"].replace("\n", "<br>")}
        if v["all_day"]:
            p.update({"calendar_event[start_at]": v["datum"], "calendar_event[end_at]": v["datum"], "calendar_event[all_day]": "true"})
        else:
            p.update({"calendar_event[start_at]": v["start"], "calendar_event[end_at]": v["end"], "calendar_event[time_zone_edited]": TZ_HINT})
        return p

    # Events that already exist in Canvas (made by this or another device, or before kalender_sync.json was lost in a
    # cloud conflict) are adopted, never created twice (Mac test 22.11.: 3 duplicates). Matched by title + day.
    existing: dict = {}
    if any(not have.get(k) for k in want):
        days = sorted(v["datum"] for v in want.values())
        evs = cv.get_all("calendar_events", {"type": "event", "context_codes[]": f"user_{me}",
                                             "start_date": days[0], "end_date": (date.fromisoformat(days[-1]) + timedelta(days=1)).isoformat()})
        if isinstance(evs, dict):          # Canvas error -> do not create anything blind this run
            rep["fehler"].append(f"Kalender lesen: {evs.get('_status')}")
            write_json(sp, have)
            return rep
        for ev in evs:
            day = ev.get("all_day_date") or (ev.get("start_at") or "")[:10]     # all-day: start_at is UTC (day before)
            if day:
                existing.setdefault((ev.get("title") or "", day), ev)

    def adopt(v):
        ev = existing.get((v["title"], v["datum"]))
        if not ev:                         # Canvas returns UTC: the local day can differ by one
            ev = next((e for (t, d), e in existing.items() if t == v["title"]
                       and abs((date.fromisoformat(d) - date.fromisoformat(v["datum"])).days) <= 1), None)
        return ev

    for key, v in want.items():
        sig = f"{v['title']}|{v['datum']}|{v['start']}|{v['end']}"
        cur = have.get(key)
        try:
            if not cur and adopt(v):
                have[key] = {"id": adopt(v)["id"], "sig": "", "datum": v["datum"]}   # next run aligns it (PUT)
                rep["uebernommen"] = rep.get("uebernommen", 0) + 1
            elif not cur:
                r = cv.s.post(cv.base + "calendar_events", data=params(v), timeout=30)
                r.raise_for_status()
                have[key] = {"id": r.json()["id"], "sig": sig, "datum": v["datum"]}
                rep["neu"] += 1
            elif cur.get("sig") != sig:
                r = cv.s.put(cv.base + f"calendar_events/{cur['id']}", data=params(v), timeout=30)
                if r.status_code == 404:                       # deleted by hand in Canvas -> create again
                    r = cv.s.post(cv.base + "calendar_events", data=params(v), timeout=30)
                    r.raise_for_status()
                    cur["id"] = r.json()["id"]
                else:
                    r.raise_for_status()
                cur["sig"] = sig
                cur["datum"] = v["datum"]
                rep["geaendert"] += 1
        except Exception as e:
            rep["fehler"].append(f"{v['title']}: {str(e)[:120]}")
    # delete only exams that were still upcoming and disappeared – past exams stay in the calendar as history
    for key in [k for k in have if not k.startswith("_") and k not in want
                and (have[k].get("datum") or "9999") >= date.today().isoformat()]:
        try:
            r = cv.s.delete(cv.base + f"calendar_events/{have[key]['id']}", timeout=30)
            if r.status_code in (200, 404):
                have.pop(key)
                rep["geloescht"] += 1
        except Exception as e:
            rep["fehler"].append(f"löschen {key}: {str(e)[:120]}")
    write_json(sp, have)
    if rep["neu"] or rep["geaendert"] or rep["geloescht"] or rep.get("uebernommen"):
        log(f"  Canvas-Kalender: {rep['neu']} neu, {rep.get('uebernommen', 0)} übernommen, {rep['geaendert']} geändert, {rep['geloescht']} entfernt")
    return rep
