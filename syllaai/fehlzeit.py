"""Absence: three clearly different levels, and "what if I miss another day".

The rule is the same in every syllabus (student handbook 5.2): up to 15 % absence per course is allowed, above 15 %
the consequences of the syllabus apply, above 40 % the student is removed from the course. So:

  ok      at least one more day can be missed without crossing the limit
  grenze  at the limit – no free day left. Also a little above it ("knapp": up to 4 points, e.g. 15.4 % or 16 %):
          the user's decision (29.11.2026) – one class day is 6–12 points, so "just over" is borderline, not a problem.
          The consequence the syllabus names from 15 % on is still shown next to it.
  ueber   clearly above the limit (from limit + 4 points = 19 %)

Unit = days with class (Roll Call counts days). Total = all class days of the term in the Canvas calendar.
The dashboard repeats stand() in JavaScript for the day picker; tests/test_fehlzeit.py compares both.
"""
from __future__ import annotations

import math
import re

LIMIT, AUS = 15.0, 40.0
TOLERANZ = 4.0             # points above the limit that still count as "at the limit"


def schwellen(rule: dict | None) -> tuple[float, float]:
    """(limit, removal line) in percent from the syllabus text ("15 % / 40 %"); the LSB values when it cannot be read."""
    nums = [float(x.replace(",", ".")) for x in re.findall(r"(\d{1,2}(?:[.,]\d+)?)\s*%", str((rule or {}).get("schwellen") or ""))]
    limit = nums[0] if nums and 0 < nums[0] < 100 else LIMIT
    # the removal line is the LAST step: "15 % / 20 % / 25 % / 30 % / 40 %" (grade steps in between) -> 40 %, not 20 %
    hoeher = [n for n in nums[1:] if limit < n <= 100]
    aus = max(hoeher) if hoeher else max(AUS, limit)
    return limit, aus


def stand(absent, total, limit: float = LIMIT, aus: float = AUS, toleranz: float = TOLERANZ) -> dict | None:
    """{'pct', 'stufe', 'knapp' (formally above the limit, inside the tolerance), 'erlaubt' (days that may be missed in
    total), 'frei' (of those still free), 'bis_aus' (further days before the removal line is crossed), 'aus' (above it)}"""
    if not total or absent is None:
        return None
    erlaubt = math.floor(total * limit / 100 + 1e-9)
    max_aus = math.floor(total * aus / 100 + 1e-9)
    frei = max(0, erlaubt - absent)
    drueber = absent * 100 >= (limit + toleranz) * total - 1e-9
    return {"pct": math.floor(absent / total * 1000 + 0.5) / 10, "stufe": "ueber" if drueber else "grenze" if frei == 0 else "ok", "knapp": absent > erlaubt and not drueber,
            "erlaubt": erlaubt, "frei": frei, "bis_aus": max(0, max_aus - absent), "aus": absent > max_aus,
            "limit": limit, "aus_grenze": aus}


DATEI = "fehlzeit.json"    # 4_student/ – the user's own notes on absences; the software never overwrites it


def entschuldigte(store) -> dict:
    """{course id: excused days} from 4_student/fehlzeit.json ({"kurse": {"<id>": {"entschuldigt": 1, "text": "…"}}})."""
    from .storage import read_json
    out = {}
    for cid, v in ((read_json(store.student(DATEI), {}) or {}).get("kurse") or {}).items():
        try:
            n = int((v or {}).get("entschuldigt") or 0)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            out[str(cid)] = n
    return out


def _mild(raw: dict, ohne: dict) -> dict:
    """Above the limit only because of excused days: shown as "at the limit", not as a problem (user, 01.12.2026).
    The percentage stays what Roll Call counts – the rule allows 15 % of excused absence, the professor decides above it."""
    if raw["stufe"] == "ueber" and ohne["stufe"] != "ueber" and not raw["aus"]:
        return {**raw, "stufe": "grenze", "knapp": False, "mild": True}
    return raw


def kurs(absent, total, rule: dict | None = None, entschuldigt: int = 0) -> dict | None:
    """Everything the course page needs: the level now and after one more missed day.
    entschuldigt = days of `absent` the user has marked as excused (doctor's note …)."""
    limit, aus = schwellen(rule)
    st = stand(absent, total, limit, aus)
    if st is None:
        return None
    exc = max(0, min(int(entschuldigt or 0), absent))
    w = stand(absent + 1, total, limit, aus) if absent < total else None
    if exc:
        ohne = stand(absent - exc, total, limit, aus)
        st = {**_mild(st, ohne), "entschuldigt": exc, "ohne": ohne["pct"]}
        if w:
            w = _mild(w, stand(absent + 1 - exc, total, limit, aus))
    return {**st, "wenn": {k: w[k] for k in ("pct", "stufe", "knapp", "frei", "aus")} if w else None}


def anwenden(course: dict, entschuldigt: int) -> dict:
    """Put the excused days into one course of lage.json (also used when the page is built, so a device with the new
    version shows them even when an older device wrote lage.json)."""
    fz = kurs(course.get("absent"), course.get("days_total"), course.get("absence_rule"), entschuldigt)
    if fz:
        course.update({"fehlzeit": fz, "excused": fz.get("entschuldigt", 0), "absence_status": fz["stufe"]})
    return course


TEXT = {"ok": ("im grünen Bereich", "in the green"), "grenze": ("an der Grenze", "at the limit"),
        "ueber": ("über der Grenze", "above the limit")}


def satz(name: str, f: dict, de: bool = True) -> str:
    """One plain line per course for the context page and the briefing."""
    k = lambda v: (f"{v:.1f}".replace(".", ",") if de else f"{v:.1f}")                     # noqa: E731
    i = 0 if de else 1
    if f["stufe"] == "ok":
        frei = (f"{f['frei']} Fehltag{'e' if f['frei'] != 1 else ''} frei" if de else f"{f['frei']} day{'s' if f['frei'] != 1 else ''} left")
    elif f["stufe"] == "grenze":
        frei = ("knapp über 15 % – grenzig, laut Syllabus kann es schon Folgen geben" if de else "just above 15 % – borderline, the syllabus may already apply") if f.get("knapp") else \
               ("kein Fehltag mehr frei, aber noch kein Problem" if de else "no day left, but no problem yet")
    else:
        frei = ("über 40 % – Ausschluss laut Regel" if de else "above 40 % – removal per the rule") if f["aus"] else \
               ("Folgen laut Syllabus" if de else "consequences per syllabus")
    w = f.get("wenn")
    more = (f"; noch ein Fehltag → {k(w['pct'])} % ({TEXT[w['stufe']][i]})" if de else
            f"; one more missed day → {k(w['pct'])} % ({TEXT[w['stufe']][i]})") if w else ""
    if f.get("entschuldigt"):
        e = f["entschuldigt"]
        exc = (f"; davon {e} Fehltag{'e' if e != 1 else ''} entschuldigt (ohne: {k(f['ohne'])} %) – über 15 % entscheidet der Dozent" if de else
               f"; {e} missed day{'s' if e != 1 else ''} excused (without: {k(f['ohne'])} %) – above 15 % the professor decides")
        if f.get("mild"):
            frei = "nur wegen entschuldigter Fehltage über 15 %" if de else "above 15 % only because of excused days"
    else:
        exc = ""
    return f"{name}: {k(f['pct'])} % – {TEXT[f['stufe']][i]} ({frei}){exc}{more}"
