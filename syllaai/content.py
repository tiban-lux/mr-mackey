"""Etappe 3a – E4 contents: every course file as full text + link (architecture: Speicher).

No originals are kept (decision 21.11.). PDF/PowerPoint/Word/Excel -> Markdown.
Pages with almost no text are flagged as graphic/scan (described by the AI on demand).
Incremental: a file is only converted again when its updated_at changed.
"""
from __future__ import annotations

import io
import re
import time
from datetime import datetime
from pathlib import Path

import requests

from .canvas import Canvas
from .crawl import local
from .storage import Store, safe_name, read_json, write_json, write_md


def _pdf(data: bytes) -> tuple[str, dict]:
    import fitz
    doc = fitz.open(stream=data, filetype="pdf")
    parts, low = [], []
    for i, p in enumerate(doc, 1):
        t = p.get_text().strip()
        if len(t) < 40:
            low.append(i)
        parts.append(f"## Seite {i}\n\n{t}")
    return "\n\n".join(parts), {"seiten": len(doc), "grafik_oder_scan_seiten": low}


def _pptx(data: bytes) -> tuple[str, dict]:
    from pptx import Presentation
    prs = Presentation(io.BytesIO(data))
    parts, low = [], []
    for i, s in enumerate(prs.slides, 1):
        txt = [sh.text_frame.text for sh in s.shapes if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip()]
        notes = s.notes_slide.notes_text_frame.text if s.has_notes_slide else ""
        if sum(len(x) for x in txt) < 40:
            low.append(i)
        parts.append(f"## Folie {i}\n\n" + "\n".join(txt) + (f"\n\n_Notizen:_ {notes}" if notes.strip() else ""))
    return "\n\n".join(parts), {"folien": len(prs.slides), "grafik_oder_scan_seiten": low}


def _docx(data: bytes) -> tuple[str, dict]:
    import docx
    d = docx.Document(io.BytesIO(data))
    out = [p.text for p in d.paragraphs if p.text.strip()]
    for t in d.tables:
        for row in t.rows:
            out.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n\n".join(out), {}


def _xlsx(data: bytes) -> tuple[str, dict]:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        out.append(f"## Blatt: {ws.title}")
        for r, row in enumerate(ws.iter_rows(values_only=True), 1):
            vals = ["" if v is None else str(v) for v in row]
            if any(vals):
                out.append(" | ".join(vals))
            if r >= 60:
                out.append("_… gekürzt_")
                break
    return "\n".join(out), {"blaetter": len(wb.worksheets)}


def _txt(data: bytes) -> tuple[str, dict]:
    return data.decode("utf-8", errors="replace"), {}


HANDLERS = {".pdf": _pdf, ".pptx": _pptx, ".docx": _docx, ".xlsx": _xlsx, ".txt": _txt, ".csv": _txt, ".md": _txt}
IMAGE = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic"}


def convert_course(cv: Canvas, store: Store, cid: int, base: Path, canvas_url: str, log=print) -> dict:
    files = read_json(store.raw(str(cid), "files.json"), []) or []
    if not isinstance(files, list):
        return {"files": 0}
    st = store.state()
    seen = st.setdefault("files_seen", {})
    stats = {"files": len(files), "converted": 0, "skipped": 0, "images": 0, "errors": 0}

    def _target(f) -> str:
        d = local(f.get("created_at"))
        return f"{d.strftime('%Y-%m-%d') if d else '0000-00-00'}_{safe_name(Path(f.get('display_name', 'file')).stem, 70)}"

    # same name + same day would overwrite each other -> add the Canvas id to those
    counts: dict[str, int] = {}
    for f in files:
        counts[_target(f)] = counts.get(_target(f), 0) + 1
    for f in files:
        fid, name, upd = str(f["id"]), f.get("display_name", "file"), f.get("updated_at")
        ext = Path(name).suffix.lower()
        t = _target(f)
        out = base / "dateien" / (f"{t}_{fid}.md" if counts[t] > 1 else f"{t}.md")
        if seen.get(fid) == upd and out.exists():
            stats["skipped"] += 1
            continue
        link = f"{canvas_url.rstrip('/')}/courses/{cid}/files/{fid}"
        meta = {"schicht": 3, "canvas_id": int(fid), "datei": name, "typ": ext.lstrip(".") or "?",
                "quelle": link, "geaendert": upd, "stand": datetime.now().date().isoformat()}
        if ext in IMAGE:
            stats["images"] += 1
            meta["grafik_beschreibung"] = "offen (KI bei Bedarf)"
            write_md(out, meta, f"# {name}\n\n_Bild – Inhalt wird bei Bedarf von der KI beschrieben. Original: {link}_")
        elif ext in HANDLERS:
            try:
                r = requests.get(f["url"], headers=cv.s.headers, timeout=120)
                cv.requests_made += 1
                text, extra = HANDLERS[ext](r.content)
                meta.update(extra)
                write_md(out, meta, f"# {name}\n\n{text.strip() or '_(kein Text gefunden – vermutlich Scan/Grafik)_'}")
                stats["converted"] += 1
            except Exception as e:  # keep going, record the gap (rule 6: unknown instead of guessing)
                stats["errors"] += 1
                meta["fehler"] = str(e)[:200]
                write_md(out, meta, f"# {name}\n\n_Konnte nicht gelesen werden – Original: {link}_")
            time.sleep(0.15)
        else:
            write_md(out, meta, f"# {name}\n\n_Dateityp {ext or '?'} wird nicht umgewandelt – Original: {link}_")
        seen[fid] = upd
        store.save_state(st)
    log(f"    Dateien {base.name}: {stats}")
    return stats
