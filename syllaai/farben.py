"""Course colours: the colour every course has on the user's Canvas dashboard, used for the same course everywhere
(sidebar, deadlines, workload chart, projects, grades).

Canvas keeps them per user (`GET users/self/colors` -> {"custom_colors": {"course_<id>": "#rrggbb", …}}).
A course without a Canvas colour gets a fixed one from a small palette, so the picture stays stable between runs.
How a colour is drawn on the dark page (lightened where needed) is decided in the page script, not here.
"""
from __future__ import annotations

import re

# Canvas' own default course colours (used only when the user has none for a course)
PALETTE = ("#0b9be3", "#e71f63", "#009606", "#d97900", "#8f3e97", "#06a3b7", "#fd5d10", "#4554a4", "#8d9900", "#f06291",
           "#1770ab", "#bd3c14", "#009688", "#65499d", "#ff2717")
_HEX = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def norm(v) -> str | None:
    """'#ABC' / 'aabbcc' -> '#aabbcc'; anything else -> None (never pass an unchecked string into the page's styles)."""
    m = _HEX.match(str(v or "").strip())
    if not m:
        return None
    h = m.group(1).lower()
    return "#" + (h if len(h) == 6 else "".join(c * 2 for c in h))


def from_canvas(payload) -> dict:
    """{'course_<id>': '#rrggbb'} from the Canvas answer; empty when the answer is not usable (error, other shape)."""
    cc = payload.get("custom_colors") if isinstance(payload, dict) else None
    if not isinstance(cc, dict):
        return {}
    return {k: norm(v) for k, v in cc.items() if str(k).startswith("course_") and norm(v)}


def kursfarben(course_ids: list, canvas: dict | None) -> dict:
    """{course id (str): {'color', 'src': 'canvas' | 'auto'}} – auto colours are handed out in the order of the course
    ids and skip colours Canvas already uses for another course."""
    canvas = canvas if isinstance(canvas, dict) else {}
    out, used = {}, set()
    for cid in course_ids:
        c = norm(canvas.get(f"course_{cid}"))
        if c:
            out[str(cid)] = {"color": c, "src": "canvas"}
            used.add(c)
    free = [p for p in PALETTE if p not in used] or list(PALETTE)
    rest = sorted((str(c) for c in course_ids if str(c) not in out), key=lambda s: (len(s), s))
    for i, cid in enumerate(rest):
        out[cid] = {"color": free[i % len(free)], "src": "auto"}
    return out
