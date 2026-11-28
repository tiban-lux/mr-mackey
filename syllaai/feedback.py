"""Feedback collector (architecture 10: "wiederkehrende Schwächen").

Source: Canvas submissions with teacher comments + score (official API, read-only).
Stored per course: _system/raw/<cid>/feedback.json (only comments by teachers, not the student's own).
The AI task "feedback" (ki.py) finds recurring strengths/weaknesses – only with enough data
(rule 6 / Abwesenheit-Prinzip: < MIN comments in a course = "nicht beurteilbar", no pattern claimed).
"""
from __future__ import annotations

from .storage import Store, read_json, write_json

MIN_COMMENTS = 3


def crawl(cv, store: Store, log=print) -> dict:
    st = store.state()
    me = st.get("user_id")
    if not me:
        me = (cv.get("users/self") or {}).get("id")
        st["user_id"] = me
        store.save_state(st)
    total = 0
    for cid, c in (st.get("courses") or {}).items():
        if c.get("info"):
            continue
        subs = cv.get_all(f"courses/{cid}/students/submissions",
                          {"student_ids[]": "self", "include[]": ["submission_comments", "assignment"]})
        if not isinstance(subs, list):
            continue
        rows = []
        for s in subs:
            com = [{"autor": k.get("author_name"), "text": (k.get("comment") or "").strip(), "datum": (k.get("created_at") or "")[:10]}
                   for k in s.get("submission_comments") or [] if k.get("author_id") != me and (k.get("comment") or "").strip()]
            a = s.get("assignment") or {}
            if com or s.get("score") is not None:
                rows.append({"aufgabe": a.get("name"), "aufgabe_id": a.get("id"), "punkte": s.get("score"),
                             "von": a.get("points_possible"), "kommentare": com})
        total += sum(len(r["kommentare"]) for r in rows)
        write_json(store.raw(str(cid), "feedback.json"), rows)
    return {"kommentare": total}


def collected(store: Store) -> dict:
    """{course_id: [rows]} with teacher comments – for the AI task and the dashboard."""
    out = {}
    for cid, c in (store.state().get("courses") or {}).items():
        rows = read_json(store.raw(str(cid), "feedback.json"), []) or []
        if rows:
            out[int(cid)] = rows
    return out
