"""Messages – Canvas Inbox (official API) + school mail (read via Claude in Chrome, see ki.py "schulmail").

Same layer logic as everything else:
- Canvas conversation with a course context -> 3_kurse/<Kurs>/nachrichten/<datum>_<betreff>.md (Schicht 3)
- without course context / school mail     -> 2_hochschule/<Uni>/nachrichten/ (Schicht 2)
Read-only: conversations are fetched with auto_mark_as_read=false – nothing is marked as read.
The AI task "hinweise" turns new messages into actions/exam formats/changes (ki.py).
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from .storage import Store, read_json, safe_name, write_json, write_md


def _strip(s: str | None) -> str:
    import html
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"[ \t]+", " ", html.unescape(s)).strip()


def crawl_inbox(cv, store: Store, log=print) -> dict:
    st = store.state()
    seen = st.setdefault("inbox_seen", {})               # conversation id -> last_message_at
    convs = cv.get_all("conversations", {"scope": "inbox"})
    if not isinstance(convs, list):
        return {"fehler": convs}
    courses = st.get("courses") or {}
    uni = (read_json(store.system("settings.json"), {}) or {}).get("layer2", {}).get("university") or "Hochschule"
    neu = 0
    for c in convs:
        cid, last = str(c["id"]), c.get("last_message_at") or ""
        if seen.get(cid) == last:
            continue
        full = cv.get(f"conversations/{cid}", {"auto_mark_as_read": "false"})
        msgs = sorted(full.get("messages") or [], key=lambda m: m.get("created_at") or "")
        ctx = (c.get("context_code") or "").replace("course_", "")
        base = store.resolve(courses[ctx]["dir"]) if ctx in courses and not courses[ctx].get("info") else store.uni_dir(uni)
        names = {p["id"]: p.get("name") for p in full.get("participants") or []}
        body = [f"# {c.get('subject') or '(ohne Betreff)'}", ""]
        for m in msgs:
            body += [f"**{names.get(m.get('author_id'), '?')}** · {(m.get('created_at') or '')[:16].replace('T', ' ')}", "",
                     _strip(m.get("body")), ""]
            atts = [a.get("display_name") for a in m.get("attachments") or []]
            if atts:
                body += ["Anhänge: " + ", ".join(atts), ""]
        d = (msgs[0].get("created_at") if msgs else last)[:10] or "0000-00-00"
        write_md(base / "nachrichten" / f"{d}_{safe_name(c.get('subject') or 'Nachricht', 60)}.md",
                 {"schicht": 3 if base != store.uni_dir(uni) else 2, "quelle": "Canvas-Inbox", "canvas_id": int(cid),
                  "letzte_nachricht": last, "kurs": ctx or None}, "\n".join(body))
        seen[cid] = last
        neu += 1
    store.save_state(st)
    if neu:
        log(f"  Canvas-Inbox: {neu} neue/aktualisierte Nachrichten")
    return {"neu": neu, "gesamt": len(convs)}


def recent_files(store: Store, since: str | None, limit: int = 40) -> list[Path]:
    """New message files (Canvas inbox, school mail, announcements) since a timestamp (ISO) – input for the AI."""
    pats = ["3_kurse/*/nachrichten/*.md", "2_hochschule/*/nachrichten/*.md", "2_hochschule/*/mail/*.md",
            "3_kurse/*/ankuendigungen/*.md"]
    out = []
    for pat in pats:
        for f in store.root.glob(pat):
            try:
                mt = datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="seconds")
            except OSError:
                continue
            if not since or mt > since:
                out.append((mt, f))
    out.sort(reverse=True)
    return [f for _, f in out[:limit]]
