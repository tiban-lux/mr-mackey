"""Grade calculator: what is safe, what is still possible, and what is needed in the parts that are still open.

"What do I need in the final to pass / to reach grade X?" – answered per course from
- the Canvas assignment groups (weight per group, points and released scores per assignment),
- the syllabus weights (AI step "kursregeln") when the Canvas groups carry no usable weights,
- the pass rules of the course (free text from the syllabus -> a minimum for the parts it names).

No AI call and no Canvas call here: only numbers that are already in the data folder.
Nothing is guessed. What is not known (grade written but not released, weights that do not add up, an exam the
syllabus names without a weight, a grade that belongs to an older hand-in) is listed in "luecken" and shown next
to the numbers, so the user sees how far the result can be trusted.

The dashboard repeats the two small formulas (stand, noetig) in JavaScript for the live "what if" sliders –
tests/test_noten.py runs both on the same data and compares the results.
"""
from __future__ import annotations

import math
import re

from . import pruefung

MAX = 20.0                 # LSB scale 0–20 (student handbook 5.1.1)
BESTEHEN = 10.0            # 9.99 or below = fail (handbook 5.1.7)
STUFEN = ((10.0, "Fair"), (12.0, "Fairly good"), (14.0, "Good"), (16.0, "Very good"), (18.0, "Excellent"))
EPS = 1e-9
_PROJEKT = {"project", "projekt", "gruppenprojekt", "teamprojekt", "presentation", "präsentation", "praesentation"}
_FUELL = {"and", "und", "the", "der", "die", "das", "of", "for", "in", "exam", "exams", "class", "course", "group", "team"}


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def auf1(v: float) -> float:
    """Round a needed grade UP to one decimal (9.31 -> 9.4): a needed grade must never be shown too low."""
    return math.ceil(v * 10 - 1e-6) / 10


# ---- the user's own corrections (4_student/noten_korrektur.json) -------------------------------------------------
def korrigieren(groups: list, korrektur: dict | None) -> list:
    """Apply the user's corrections to the Canvas groups before anything is computed.

    korrektur = {"<assignment id>": {"von": 50, "punkte": 45, "grund": "...", "zeit": "..."}} – "von" replaces the
    possible points, "punkte" the score (both optional). Used when Canvas carries a known typo (seen: a mid-term out
    of 50 entered as out of 60). The assignment is marked "korrigiert" so the dashboard and Claude can say so."""
    if not isinstance(groups, list) or not isinstance(korrektur, dict) or not korrektur:
        return groups
    for g in groups:
        for a in (g or {}).get("assignments") or []:
            k = korrektur.get(str(a.get("id")))
            if not isinstance(k, dict):
                continue
            if isinstance(k.get("von"), (int, float)) and k["von"] > 0:
                a["points_possible"] = float(k["von"])
            s = a.get("submission")
            if isinstance(k.get("punkte"), (int, float)) and isinstance(s, dict):
                s["score"] = float(k["punkte"])
            a["korrigiert"] = {"grund": k.get("grund"), "zeit": k.get("zeit")}
    return groups


# ---- released scores ---------------------------------------------------------------------------------------------
def freigegeben(groups: list) -> list[dict]:
    """One row per released score: {id, gi (index of the group it counts for), w, name, gruppe, score, pp,
    assumed (0 possible points -> counted on the 0–20 scale), veraltet (a newer hand-in is not graded yet), moved}."""
    groups = groups if isinstance(groups, list) else []
    rows = []
    for gi, g in enumerate(groups):
        w = _f(g.get("group_weight"))
        for a in g.get("assignments") or []:
            s = a.get("submission") or {}
            if s.get("score") is None or not s.get("posted_at") or s.get("excused") or "mitigating" in (a.get("name") or "").lower():
                continue
            pp, assumed = _f(a.get("points_possible")), False
            if not pp > 0:
                # external tools (New Quizzes) report 0 possible points. An exam score on the 0–20 scale is still a
                # grade; anything else with 0 points is a completion marker (score 0 or 1), not a grade.
                if not (pruefung.kind(a.get("name"))[0] and 0 < s["score"] <= 20):
                    continue
                pp, assumed = MAX, True
            rows.append({"id": a.get("id"), "gi": gi, "w": w, "name": a.get("name") or "", "gruppe": g.get("name") or "",
                         "score": s["score"], "pp": pp, "assumed": assumed,
                         # Canvas: the score was given for an earlier attempt, the current hand-in is not graded yet
                         "veraltet": s.get("grade_matches_current_submission") is False,
                         "korrigiert": bool(a.get("korrigiert"))})
    # an exam filed in a group without weight (seen: the mid-term under "Attendance") counts for the weighted group
    # named like it – only if exactly one such group exists and it holds no released score itself
    used = {r["gi"] for r in rows}
    for r in rows:
        k = pruefung.kind(r["name"])
        if r["w"] > 0 or not k[0]:
            continue
        home = [i for i, g in enumerate(groups) if _f(g.get("group_weight")) > 0 and i not in used
                and pruefung._fits(k, pruefung.kind(g.get("name")))]
        if len(home) == 1:
            r.update(gi=home[0], w=_f(groups[home[0]].get("group_weight")), gruppe=groups[home[0]].get("name") or "", moved=True)
    return rows


def bisher(groups: list) -> dict:
    """Weighted grade of everything released so far (0–20): {'grade20', 'basis_weight', 'parts'}."""
    groups = groups if isinstance(groups, list) else []
    rows = freigegeben(groups)
    num = den = 0.0
    parts = []
    for gi, g in enumerate(groups):
        mine = [r for r in rows if r["gi"] == gi]
        w = next((r["w"] for r in mine), _f(g.get("group_weight")))
        for r in mine:
            parts.append({"name": r["name"], "score": r["score"], "points": r["pp"], "group": g.get("name"), "weight": w,
                          **({"angenommen": True} if r["assumed"] else {}), **({"veraltet": True} if r["veraltet"] else {}),
                        **({"korrigiert": True} if r.get("korrigiert") else {})})
        pp = sum(r["pp"] for r in mine)
        if w > 0 and pp > 0:
            num += w * sum(r["score"] for r in mine) / pp
            den += w
    return {"grade20": round(num / den * MAX, 1) if den else None, "basis_weight": den, "parts": parts}


# ---- parts of the course grade -------------------------------------------------------------------------------------
def _wartet(a: dict) -> bool:
    """An assignment that can still bring a grade into its group."""
    name = (a.get("name") or "").lower()
    sub = a.get("submission") or {}
    if "mitigating" in name or "roll call" in name:
        return False
    if "not_graded" in (a.get("submission_types") or []) or a.get("grading_type") == "not_graded":
        return False
    if sub.get("excused") or a.get("omit_from_final_grade"):
        return False
    return not (sub.get("score") is not None and sub.get("posted_at"))     # released already (grade or completion mark)


def _verdeckt(a: dict) -> bool:
    """Graded in Canvas, but the grade is not released to the student yet."""
    sub = a.get("submission") or {}
    return sub.get("workflow_state") == "graded" and sub.get("score") is None


def _teil(name: str, gewicht: float, mine: list[dict], pend: list[dict]) -> dict:
    k = pruefung.kind(name)
    pp = sum(r["pp"] for r in mine)
    anteil = sum(r["score"] for r in mine) / pp if pp > 0 else None
    bekannt, vorlaeufig = (1.0 if mine else 0.0), False
    if mine and pend:
        ppo = [_f(a.get("points_possible")) for a in pend]
        if all(p > 0 for p in ppo) and not any(r["assumed"] for r in mine):
            bekannt = pp / (pp + sum(ppo))                 # Canvas adds the points of a group: the open share is known
        else:
            vorlaeufig = True                              # open share unknown -> current ratio, clearly marked
    status = ("teilweise" if pend else "benotet") if mine else ("verdeckt" if any(_verdeckt(a) for a in pend) else "offen")
    return {"name": (name or "").strip(), "gewicht": gewicht, "status": status,
            "anteil": round(anteil, 4) if anteil is not None else None,
            "note20": round(anteil * MAX, 2) if anteil is not None else None,
            "bekannt": round(bekannt, 4), "art": k[0], "nr": k[1], "mind20": None,
            **({"vorlaeufig": True} if vorlaeufig else {}),
            "posten": [{"id": r["id"], "name": r["name"], "score": r["score"], "points": r["pp"],
                        **({"angenommen": True} if r["assumed"] else {}), **({"veraltet": True} if r["veraltet"] else {}),
                        **({"korrigiert": True} if r.get("korrigiert") else {})}
                       for r in mine],
            "wartet": [{"name": a.get("name") or "", **({"verdeckt": True} if _verdeckt(a) else {})} for a in pend]}


def _teile_canvas(groups: list, rows: list[dict]) -> list[dict]:
    out = []
    for gi, g in enumerate(groups):
        w = _f(g.get("group_weight"))
        if w <= 0:
            continue
        mine = [r for r in rows if r["gi"] == gi]
        ids = {r["id"] for r in mine}
        pend = [a for a in g.get("assignments") or [] if a.get("id") not in ids and _wartet(a)]
        out.append(_teil(g.get("name") or "", w, mine, pend))
    return out


def _woerter(s: str | None) -> set[str]:
    return {t for t in pruefung.tokens(s) if len(t) > 2 and t not in _FUELL and not t.isdigit()}


def _teile_syllabus(weights: dict, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Parts as the syllabus names them. Released scores are attached by name (exam kind first, then shared words);
    a score that fits no part or more than one is returned as 'lost' and reported."""
    names = [n for n, w in weights.items() if _f(w) > 0]
    got: dict[str, list] = {n: [] for n in names}
    lost = []
    for r in rows:
        hits = []
        for src in (r["name"], r["gruppe"]):
            k = pruefung.kind(src)
            if k[0] and not hits:
                hits = [n for n in names if pruefung._fits(k, pruefung.kind(n)) or pruefung._fits((k[0], None), pruefung.kind(n))]
        if len(hits) != 1:
            words = _woerter(r["name"]) | _woerter(r["gruppe"])
            sc = sorted(((len(words & _woerter(n)), n) for n in names), reverse=True)
            hits = [sc[0][1]] if sc and sc[0][0] > 0 and (len(sc) == 1 or sc[1][0] < sc[0][0]) else []
        if len(hits) == 1:
            got[hits[0]].append(r)
        else:
            lost.append(r)
    return [_teil(n, _f(weights[n]), got[n], []) for n in names], lost


# ---- pass rule of the course -> minimum per part -------------------------------------------------------------------
_PRUEF_ALLG = re.compile(r"(?<!final )(?<!finals )(?<!midterm )\b(exams?|examinations?|tests?|prüfung(en)?|klausur(en)?)\b")


def mindest(pass_rules: dict | None, teile: list[dict]) -> bool:
    """Sets 'mind20' on the parts the pass rule names ("A minimum of 50% on the final exam"). True = a part was found.
    The original wording is always shown next to it – this is a reading aid, not a ruling."""
    if not isinstance(pass_rules, dict):
        return False
    wort, wofuer = str(pass_rules.get("wortlaut") or ""), str(pass_rules.get("gilt_fuer") or "")
    # the percentage next to "minimum" first: "Every test represents 30% of the final grade … A minimum of 50% must be
    # achieved" means 50 %, not 30 % (seen 16.12.2026, Management Fundamentals)
    mind = r"(?:mind\.?|mindestens|minimum|at least)\D{0,20}?(\d{1,3})(?:[.,]\d+)?\s*%"
    m = re.search(mind, wort, re.I) or re.search(mind, wofuer, re.I) or re.search(r"(\d{1,3})(?:[.,]\d+)?\s*%", wort)
    if not m or not 0 < int(m.group(1)) <= 100:
        return False
    need = int(m.group(1)) / 100 * MAX
    text = " ".join(pruefung.tokens(wort + " " + wofuer))
    tk = set(text.split())
    allg = bool(_PRUEF_ALLG.search(text))
    hit = False
    for t in teile:
        name = set(pruefung.tokens(t["name"]))
        if "peer" in name or "survey" in name:
            continue
        ok = (t["art"] == "final" and (bool({"final", "finals"} & tk) or allg)) \
            or (t["art"] == "midterm" and ("midterm" in tk or allg)) \
            or (t["art"] == "exam" and allg) \
            or (not t["art"] and bool(_PROJEKT & name) and bool(_PROJEKT & tk))
        if ok:
            t["mind20"] = round(need, 2)
            hit = True
    return hit


# ---- the two formulas (repeated in the dashboard script) ---------------------------------------------------------
def stand(teile: list[dict], x: dict | None = None) -> dict:
    """Where the course grade stands. x = assumptions {part index: grade 0–20} for the open share of a part
    (for a fully graded part an assumption replaces the grade – "what if this gets re-graded").
    sicher20 = grade if every open part ended with 0, max20 = if every open part ended with 20."""
    x = x or {}
    W = sum(t["gewicht"] for t in teile)
    if W <= 0:
        return {"gewicht": 0.0, "sicher20": None, "max20": None, "bisher20": None, "offen_gewicht": 0.0,
                "bekannt_gewicht": 0.0, "prognose20": None}
    S = O = K = P = 0.0
    komplett = True
    for i, t in enumerate(teile):
        w, b, r = t["gewicht"], t["bekannt"], t["anteil"] or 0.0
        S += w * b * r
        K += w * b
        O += w * (1 - b)
        xi = x.get(i, x.get(str(i)))
        if xi is not None and b >= 1:
            P += w * _f(xi) / MAX                        # what-if on a graded part
        else:
            P += w * b * r
            if b < 1:
                if xi is None:
                    komplett = False
                else:
                    P += w * (1 - b) * _f(xi) / MAX
    return {"gewicht": round(W, 2), "sicher20": round(S / W * MAX, 2), "max20": round((S + O) / W * MAX, 2),
            "bisher20": round(S / K * MAX, 2) if K > 0 else None, "offen_gewicht": round(O, 2), "bekannt_gewicht": round(K, 2),
            "prognose20": round(P / W * MAX, 2) if komplett else None}


def noetig(teile: list[dict], ziel: float, fokus: int | None = None, x: dict | None = None) -> dict:
    """What is needed to end at 'ziel' (0–20).
    fokus None: the average needed over ALL open parts together.
    fokus i:    the grade needed in part i, when the other open parts end as assumed in x (missing = 0).
    -> {'status': 'sicher' | 'offen' | 'unmoeglich' | 'fertig', 'noetig20', 'max20' (best reachable), 'regel' (minimum of the pass rule decides)}"""
    x = x or {}
    W = sum(t["gewicht"] for t in teile)
    if W <= 0:
        return {"status": "fertig", "noetig20": None, "max20": None, "regel": False}
    basis = offen = 0.0
    mind = 0.0
    for i, t in enumerate(teile):
        w, b, r = t["gewicht"], t["bekannt"], t["anteil"] or 0.0
        xi = x.get(i, x.get(str(i)))
        if fokus is None:
            basis += w * b * r
            offen += w * (1 - b)
        elif i == fokus:
            basis += w * b * r
            offen += w * (1 - b)
            mind = _f(t.get("mind20"))
        elif xi is not None and b >= 1:
            basis += w * _f(xi) / MAX
        else:
            basis += w * b * r + w * (1 - b) * _f(xi) / MAX
    best = (basis + offen) / W * MAX
    if offen <= EPS:
        return {"status": "fertig", "noetig20": None, "max20": round(best, 2), "regel": False}
    roh = (ziel / MAX * W - basis) / offen * MAX
    if roh > MAX + 1e-6:
        return {"status": "unmoeglich", "noetig20": None, "max20": round(best, 2), "regel": False}
    regel = mind > roh + 1e-6
    brauch = max(roh, mind)
    if brauch <= 1e-6:
        return {"status": "sicher", "noetig20": 0.0, "max20": round(best, 2), "regel": False}
    return {"status": "offen", "noetig20": auf1(brauch), "max20": round(best, 2), "regel": regel}


def fokus_teil(teile: list[dict]) -> int | None:
    """The part "what do I need in the final?" refers to: the open final, else the last open exam, else the
    heaviest open part."""
    offen = [(i, t) for i, t in enumerate(teile) if t["bekannt"] < 1]
    if not offen:
        return None
    for art in ("final", "exam", "midterm"):
        hit = [i for i, t in offen if t["art"] == art and t["status"] != "verdeckt"]
        if hit:
            return hit[-1]
    return max(offen, key=lambda it: (it[1]["status"] != "verdeckt", it[1]["gewicht"] * (1 - it[1]["bekannt"])))[0]


def annahme(teile: list[dict], ziel: float) -> tuple[float, str]:
    """Default assumption for the other open parts: the average of what is graded so far; nothing graded yet ->
    exactly the target. ('bisher' | 'ziel')"""
    b = stand(teile)["bisher20"]
    return (b, "bisher") if b is not None else (ziel, "ziel")


# ---- everything for one course ---------------------------------------------------------------------------------------
def _passt(ex: dict, teile: list[dict]) -> bool:
    want = pruefung.kind(ex.get("art"))
    for t in teile:
        if pruefung._fits(want, (t["art"], t["nr"])):
            return True
    if re.search(r"(?i)präsentation|praesentation|presentation|pitch|projekt|project", f"{ex.get('art', '')} {ex.get('format', '')}"):
        return any(_PROJEKT & set(pruefung.tokens(t["name"])) for t in teile)
    return False


def rechner(groups: list, gewichte_syllabus: dict | None = None, pass_rules: dict | None = None,
            exams: list | None = None) -> dict:
    """The whole calculator for one course (goes into lage.json as course['noten'])."""
    groups = groups if isinstance(groups, list) else []
    rows = freigegeben(groups)
    luecken: list[dict] = []
    cw = sum(_f(g.get("group_weight")) for g in groups if _f(g.get("group_weight")) > 0)
    sw = {str(k): _f(v) for k, v in (gewichte_syllabus or {}).items() if _f(v) > 0} if isinstance(gewichte_syllabus, dict) else {}
    ssum = sum(sw.values())
    lost: list[dict] = []
    if abs(cw - 100) <= 0.5 or (cw > 0 and not abs(ssum - 100) <= 0.5):
        teile, quelle = _teile_canvas(groups, rows), "canvas"
        lost = [r for r in rows if r["w"] <= 0 and not pruefung.NOT_AN_EXAM.search(r["name"])]
    elif sw:
        (teile, lost), quelle = _teile_syllabus(sw, rows), "syllabus"
        luecken.append({"art": "quelle_syllabus"})
    else:
        teile, quelle = [], None
        luecken.append({"art": "keine_gewichte"})
    W = sum(t["gewicht"] for t in teile)
    if teile and abs(W - 100) > 0.5:
        luecken.append({"art": "gewichte_summe", "summe": round(W, 1)})
    for r in lost:                                   # a released score that counts for no weighted part
        luecken.append({"art": "ohne_gewicht", "posten": r["name"]})
    hat_regel = mindest(pass_rules, teile)
    if isinstance(pass_rules, dict) and (pass_rules.get("wortlaut") or pass_rules.get("gilt_fuer")) and not hat_regel:
        luecken.append({"art": "regel_ohne_teil"})
    for t in teile:
        if t["status"] == "verdeckt":
            luecken.append({"art": "verdeckt", "teil": t["name"]})
        if t.get("vorlaeufig"):
            luecken.append({"art": "vorlaeufig", "teil": t["name"], "anzahl": len(t["wartet"])})
        for p in t["posten"]:
            if p.get("veraltet"):
                luecken.append({"art": "veraltet", "teil": t["name"], "posten": p["name"]})
            if p.get("angenommen"):
                luecken.append({"art": "skala_angenommen", "teil": t["name"], "posten": p["name"]})
        if t["mind20"] and t["bekannt"] >= 1 and t["note20"] is not None and t["note20"] + 1e-6 < t["mind20"]:
            luecken.append({"art": "unter_grenze", "teil": t["name"], "note20": t["note20"], "mind20": t["mind20"]})
    for ex in exams or []:
        if isinstance(ex, dict) and not ex.get("entfaellt") and teile and not _passt(ex, teile):
            luecken.append({"art": "pruefung_ohne_gewicht", "pruefung": str(ex.get("art") or "")})
    st = stand(teile)
    f = fokus_teil(teile)
    ziele, im_fokus = [], []
    for z, name in STUFEN:
        ziele.append({"ziel": z, "name": name, **noetig(teile, z)})
        if f is not None:
            a, woher = annahme(teile, z)
            x = {i: a for i, t in enumerate(teile) if i != f and t["bekannt"] < 1}
            im_fokus.append({"ziel": z, "name": name, "annahme20": round(a, 2), "annahme": woher, **noetig(teile, z, f, x)})
    return {"quelle": quelle, "teile": teile, "luecken": luecken, **st, "ziele": ziele, "fokus": f, "fokus_ziele": im_fokus,
            "regel": {"wortlaut": pass_rules.get("wortlaut"), "gilt_fuer": pass_rules.get("gilt_fuer")} if isinstance(pass_rules, dict) else None}


LUECKE = {
    "keine_gewichte": ("keine Gewichte gefunden (weder in Canvas noch im Syllabus) – nicht berechenbar",
                       "no weights found (neither in Canvas nor in the syllabus) – cannot be calculated"),
    "quelle_syllabus": ("Gewichte aus dem Syllabus (Canvas hat keine) – Noten nach Namen zugeordnet",
                        "weights from the syllabus (Canvas has none) – grades matched by name"),
    "gewichte_summe": ("Gewichte ergeben {summe} % statt 100 % – auf dieser Basis gerechnet",
                       "weights add up to {summe} % instead of 100 % – calculated on that basis"),
    "ohne_gewicht": ("„{posten}“ ist benotet, liegt aber in einer Gruppe ohne Gewicht – nicht eingerechnet",
                     "“{posten}” is graded but sits in a group without weight – not included"),
    "regel_ohne_teil": ("die Bestehensgrenze aus dem Syllabus passt zu keinem Notenteil – Wortlaut lesen",
                        "the pass rule from the syllabus fits none of the graded parts – read the wording"),
    "verdeckt": ("„{teil}“: schon bewertet, Note noch nicht freigegeben", "“{teil}”: already marked, grade not released yet"),
    "vorlaeufig": ("„{teil}“: hier kommen noch Noten dazu – Stand vorläufig", "“{teil}”: more grades to come here – provisional"),
    "veraltet": ("„{posten}“: die Note gehört zu einer früheren Abgabe – die neue Abgabe ist noch nicht bewertet",
                 "“{posten}”: the grade belongs to an earlier hand-in – the new one is not marked yet"),
    "skala_angenommen": ("„{posten}“: Canvas nennt keine Höchstpunktzahl – als Note von 20 gerechnet",
                         "“{posten}”: Canvas gives no maximum – counted as a grade out of 20"),
    "unter_grenze": ("„{teil}“: {note20} / 20 liegt unter der Mindestnote {mind20} aus dem Syllabus",
                     "“{teil}”: {note20} / 20 is below the minimum of {mind20} from the syllabus"),
    "pruefung_ohne_gewicht": ("Prüfung „{pruefung}“ steht im Syllabus, hat aber kein Gewicht in der Notentabelle – nicht eingerechnet",
                              "exam “{pruefung}” is in the syllabus but has no weight in the grade table – not included"),
}


def luecke_text(l: dict, de: bool = True) -> str:
    t = LUECKE.get(l.get("art"))
    if not t:
        return str(l.get("art"))
    try:
        return t[0 if de else 1].format(**{k: (f"{v:g}" if isinstance(v, float) else v) for k, v in l.items()})
    except (KeyError, IndexError, ValueError):
        return t[0 if de else 1]


def satz(c: dict, de: bool = True) -> str | None:
    """One plain sentence per course for the context page and the briefing: what is needed to pass."""
    n = c.get("noten") or {}
    if not n.get("teile"):
        return None
    z = next((q for q in n.get("ziele") or [] if q["ziel"] == BESTEHEN), None)
    f = next((q for q in n.get("fokus_ziele") or [] if q["ziel"] == BESTEHEN), None)
    k = lambda v: (f"{v:.1f}".replace(".", ",") if de else f"{v:.1f}")                      # noqa: E731
    if not z:
        return None
    if z["status"] == "fertig":
        return (f"alles benotet – Endnote {k(n['sicher20'])}" if de else f"everything graded – final grade {k(n['sicher20'])}")
    if z["status"] == "sicher":
        return "Bestehen ist schon sicher" if de else "passing is already safe"
    if z["status"] == "unmoeglich":
        return (f"Bestehen rechnerisch nicht mehr möglich (höchstens {k(z['max20'])})" if de
                else f"passing is no longer possible by the numbers (at most {k(z['max20'])})")
    teil = n["teile"][n["fokus"]] if n.get("fokus") is not None else None
    rest = (f"im Schnitt {k(z['noetig20'])} / 20 in allem, was noch offen ist ({n['offen_gewicht']:g} % der Note)" if de
            else f"an average of {k(z['noetig20'])} / 20 across everything still open ({n['offen_gewicht']:g} % of the grade)")
    if teil and f and f["status"] == "offen":
        wie = ("dein Schnitt bisher" if f["annahme"] == "bisher" else "genau bestanden") if de else \
              ("your average so far" if f["annahme"] == "bisher" else "exactly a pass")
        return (f"zum Bestehen {rest}; in „{teil['name']}“ mind. {k(f['noetig20'])} / 20, wenn der Rest bei {k(f['annahme20'])} liegt ({wie})"
                if de else
                f"to pass: {rest}; in “{teil['name']}” at least {k(f['noetig20'])} / 20 if the rest ends at {k(f['annahme20'])} ({wie})")
    return ("zum Bestehen " if de else "to pass: ") + rest
