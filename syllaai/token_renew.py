"""Canvas token: renew automatically before it expires (many schools allow at most ~30 days).

Uses the official Canvas API with the current token: POST /users/self/tokens -> new token (30 days),
check it works, store it on this device only, then delete the old token (by id).
Meta (id + expiry) next to the token file. Compatible with the older ~/.canvas/token_meta.json (earlier installs).
"""
from __future__ import annotations

import json
import os
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

DAYS_VALID = 30
RENEW_BEFORE = timedelta(days=4)


def meta_path(token_file: Path) -> Path:
    legacy = Path.home() / ".canvas" / "token_meta.json"
    if token_file.resolve() == (Path.home() / ".canvas_token").resolve() and legacy.exists():
        return legacy
    return token_file.with_name(token_file.name + ".meta.json")


def _write_private(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def status(cfg) -> dict:
    tf = Path(cfg.token_file).expanduser()
    m = json.loads(meta_path(tf).read_text(encoding="utf-8")) if meta_path(tf).exists() else {}
    exp = m.get("expires_at")
    days = None
    if exp:
        days = (datetime.fromisoformat(exp.replace("Z", "+00:00")) - datetime.now(timezone.utc)).days
    return {"expires_at": exp, "tage_uebrig": days, "id": m.get("id")}


def renew_if_needed(cfg, force: bool = False, log=print) -> dict:
    """Returns {'erneuert': bool, ...}. Never deletes the old token before the new one is verified."""
    tf = Path(cfg.token_file).expanduser()
    mp = meta_path(tf)
    meta = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else {}
    now = datetime.now(timezone.utc)
    if meta.get("expires_at") and not force:
        exp = datetime.fromisoformat(meta["expires_at"].replace("Z", "+00:00"))
        if exp - now > RENEW_BEFORE:
            return {"erneuert": False, "gueltig_bis": meta["expires_at"][:10]}
    base = cfg.canvas_url.rstrip("/") + "/api/v1"
    old = tf.read_text(encoding="utf-8").strip()
    new_exp = (now + timedelta(days=DAYS_VALID)).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = requests.post(f"{base}/users/self/tokens", headers={"Authorization": f"Bearer {old}"},
                      data={"token[purpose]": f"Mr. Mackey ({socket.gethostname()}) auto-renew",
                            "token[expires_at]": new_exp}, timeout=30)
    if r.status_code not in (200, 201):
        return {"erneuert": False, "fehler": f"Canvas {r.status_code}: {r.text[:200]}"}
    j = r.json()
    new = j.get("token") or j.get("visible_token")
    if not new:
        return {"erneuert": False, "fehler": "Canvas hat keinen neuen Token geliefert"}
    chk = requests.get(f"{base}/users/self/profile", headers={"Authorization": f"Bearer {new}"}, timeout=30)
    if chk.status_code != 200:
        return {"erneuert": False, "fehler": f"neuer Token funktioniert nicht ({chk.status_code}) – alter bleibt"}
    _write_private(tf, new)
    _write_private(mp, json.dumps({"id": j.get("id"), "expires_at": j.get("expires_at") or new_exp}))
    if meta.get("id"):
        try:
            requests.delete(f"{base}/users/self/tokens/{meta['id']}", headers={"Authorization": f"Bearer {new}"}, timeout=30)
        except Exception:
            pass
    log(f"  Canvas-Token erneuert, gültig bis {new_exp[:10]}")
    return {"erneuert": True, "gueltig_bis": new_exp[:10]}
