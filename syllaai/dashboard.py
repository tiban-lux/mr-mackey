"""Etappe 6 – Dashboard (architecture 09_Ablauf: Lage). One clickable local page:
overview (all courses compared) -> course detail; deadlines, attendance, grades.
Etappe 8 adds the "Lernen" view (summaries, cards, quiz) from lernen/lernstoff.json.
Design per draft v1 (Kazi Mithu structure, CodedThemes mood, scarlet accent, DE/EN).

Two ways to open it:
- `python -m syllaai app`  -> local program (app.py), progress is saved into the SyllaAI folder
- dashboard.html           -> static file, progress only in this browser
"""
from __future__ import annotations

import json
from pathlib import Path

from . import lernen
from .storage import Store, read_json

ASSETS = Path(__file__).parent / "assets"


def logo() -> str:
    """The logo for the page (default drawing, or the user's own logo on this device – symbole.py).
    The page colours the shirt of an SVG with the accent colour."""
    from . import symbole
    return symbole.markup()


def _js(obj) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def page(store: Store) -> str:
    lage = read_json(store.system("lage.json"))
    if not lage:
        return waiting_page(store)
    last = read_json(store.system("letzter_lauf.json"), {}) or {}
    lage["lauf"] = {k: last.get(k) for k in ("ok", "fehler", "ende", "geraet")}
    tok = ((last.get("schritte") or {}).get("token") or {})
    lage["lauf"]["token_fehler"] = tok.get("fehler")
    from . import fehlzeit
    exc = fehlzeit.entschuldigte(store)          # also here: lage.json may come from a device with an older version
    for c in lage.get("courses") or []:
        if exc.get(str(c.get("id"))) and not c.get("excused"):
            fehlzeit.anwenden(c, exc[str(c["id"])])
    lage["kanal"] = read_json(store.system("kanal_status.json"), {}) or {}
    from . import feedback as fb
    lage["feedback"] = {"kommentare": {str(k): v for k, v in fb.collected(store).items()},
                        "muster": read_json(store.student("feedback.json"), {}) or {}}
    try:
        from . import ki
        lage["ki"] = ki.status(store)
    except Exception as e:            # status display must never break the page
        lage["ki"] = {"claude": True, "fehlgeschlagen": [{"titel": "Status", "fehler": str(e)}]}
    try:                              # live: right while a run is still reading (lage.json is only written before/after)
        from . import einrichtung
        lage["einrichtung"], lage["selbstcheck"] = einrichtung.fuer_seite(store, lage)
    except Exception:                 # status display must never break the page
        lage.setdefault("einrichtung", None)
        lage.setdefault("selbstcheck", [])
    kurse = lernen.load_all(store)   # no time plan (learning is not tied to dates; readiness in % instead)
    lern = {"muttersprache": lage.get("language", "en"), "kurse": {str(k): v for k, v in kurse.items()}}
    head = (ASSETS / "_head.html").read_text(encoding="utf-8")
    body = (ASSETS / "_body.html").read_text(encoding="utf-8")
    from . import projekte
    proj = projekte.laden(store)        # team from Canvas groups (measured) beats "unknown"
    settings = read_json(store.system("settings.json"), {}) or {}
    sprachen = settings.get("sprachen") or [settings.get("language", "en")] + (["en"] if settings.get("language") != "en" else [])
    ui_tr = {l: read_json(store.system(f"ui_{l}.json")) for l in sprachen if l not in ("de", "en")}
    lage["sprachen"] = sprachen
    lage["ui_tr"] = {k: v for k, v in ui_tr.items() if v}
    from . import inhalt
    lage["inhalt_tr"] = {l: inhalt.load(store, l) for l in sprachen if l != settings.get("language", "en")}
    eigen = read_json(store.system("eigene_dateien.json"), {}) or {}
    body = body.replace("<!--__LOGO__-->", logo()).replace("/*__EIGEN_JSON__*/", _js(eigen))
    body = (body.replace("/*__LAGE_JSON__*/", _js(lage)).replace("/*__LERN_JSON__*/", _js(lern))
                .replace("/*__PROJ_JSON__*/", _js(proj)))
    return head + "\n" + body


def waiting_page(store: Store) -> str:
    """Before the first run has finished (new install, or a second device whose cloud folder is still syncing)."""
    import html
    last = read_json(store.system("letzter_lauf.json"), {}) or {}
    err = last.get("fehler") if last and not last.get("ok") else None
    detail = (f"<p style='color:#e5484d'>Last run failed: {html.escape(str(err)[:300])}</p><p>Terminal: <code>syllaai status</code></p>"
              if err else "<p>The first run collects Canvas and lets Claude read your courses – this takes 20–60 minutes. "
                          "You can close this window; it also refreshes by itself.</p>")
    return ("<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=30><title>Mr. Mackey</title>"
            "<link rel=icon href=/favicon.ico>"
            "<body style='font-family:system-ui;background:#111;color:#eee;padding:48px;max-width:640px'>"
            "<div style='width:72px;height:72px;margin-bottom:18px'>" + logo() + "</div>"
            "<h2>Mr. Mackey is preparing your data …</h2>" + detail +
            "<p style='color:#888;font-size:13px'>Second device? The data comes via your cloud folder – it appears as soon as it has synced.</p>")


def build(store: Store) -> Path:
    lernen.write_summaries(store)
    out = store.root / "dashboard.html"
    out.write_text(page(store), encoding="utf-8")
    return out
