"""One writer per data folder (issue: duplicate files in iCloud, 13.12.2026).

Several computers share one cloud folder. Only ONE of them may write the program's files (runs, healing of
sync conflicts, refresh button); every other device only reads and builds its page live.

The writer holds the badge `_system/schreiber.json` ({geraet_id, geraet, rolle, seit, zuletzt}):
- role "zweit" never writes.
- no badge, or the badge shows no sign of life for VERALTET_H hours: a "haupt" or "auto" device takes it.
- the badge belongs to another device and is fresh: this device does NOT write – also not with role "haupt".
  A "haupt" device facing an "auto" holder leaves a hand-over wish (`schreiber_wunsch.json`); the "auto" holder
  hands the badge over at the start of its next run, only then the "haupt" device writes.
- a conflict copy of the badge itself: the older "seit" wins (same answer on every device).

Limit (honest): if the sync client of one device hangs, that device does not see the other's fresh badge and
takes it after VERALTET_H hours. Then the sync-jam brake in storage.sturm() is the safety net: as soon as
conflict copies pile up, every device stops writing until it is quiet again.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

VERALTET_H = 6
AUSWEIS = "schreiber.json"
WUNSCH = "schreiber_wunsch.json"


def _me() -> tuple[str, str]:
    from .__main__ import device_id, device_name
    return device_id(), device_name()


def _ts(v) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def lesen(store) -> dict | None:
    """Current badge. Conflict copies of the badge ("schreiber 2.json", "schreiber(1).json") are considered too:
    among the badges with a sign of life the one with the oldest "seit" wins – deterministic on every device."""
    from .storage import read_json, conflict_original
    kand = []
    for p in sorted(store.system().glob("schreiber*.json")):
        o = conflict_original(p)
        if p.name != AUSWEIS and (o is None or o.name != AUSWEIS):
            continue
        a = read_json(p, None)
        if isinstance(a, dict) and a.get("geraet_id"):
            kand.append(a)
    if not kand:
        return None
    kand.sort(key=lambda a: (str(a.get("seit") or "9999"), str(a.get("geraet_id"))))
    return kand[0]


def _veraltet(a: dict, now: datetime) -> bool:
    z = _ts(a.get("zuletzt")) or _ts(a.get("seit"))
    return z is None or now - z > timedelta(hours=VERALTET_H)


def _schreiben(store, me_id: str, me_name: str, rolle: str, seit: str, now: datetime) -> dict:
    from .storage import write_json
    a = {"geraet_id": me_id, "geraet": me_name, "rolle": rolle, "seit": seit,
         "zuletzt": now.isoformat(timespec="seconds")}
    write_json(store.system(AUSWEIS), a)
    return a


def pruefen(store, rolle: str, now: datetime | None = None, uebernehmen: bool = True) -> dict:
    """{"darf": bool, "grund": str, "inhaber": badge|None, "warnung": str|None}.
    With uebernehmen=True a free/stale badge is taken and the own badge is refreshed (call only right before writing)."""
    from .storage import read_json, write_json
    now = now or datetime.now()
    me_id, me_name = _me()
    rolle = rolle or "haupt"
    a = lesen(store)
    if rolle == "zweit":
        return {"darf": False, "grund": "zweitgeraet", "inhaber": a, "warnung": None}
    if a and a.get("geraet_id") == me_id:
        w = read_json(store.system(WUNSCH), None)
        if rolle == "auto" and isinstance(w, dict) and w.get("geraet_id") and w["geraet_id"] != me_id \
                and not _veraltet({"zuletzt": w.get("zeit")}, now):
            # a "haupt" device asked for the badge: hand it over, do not write any more
            if uebernehmen:
                write_json(store.system(AUSWEIS), {"geraet_id": w["geraet_id"], "geraet": w.get("geraet"), "rolle": "haupt",
                                                   "seit": now.isoformat(timespec="seconds"),
                                                   "zuletzt": now.isoformat(timespec="seconds")})
            return {"darf": False, "grund": "uebergeben", "inhaber": a, "warnung": None, "wunsch_geraet": w.get("geraet")}
        if uebernehmen:
            z = _ts(a.get("zuletzt"))
            if z is None or now - z > timedelta(minutes=10) or a.get("rolle") != rolle:
                a = _schreiben(store, me_id, me_name, rolle, a.get("seit") or now.isoformat(timespec="seconds"), now)
        return {"darf": True, "grund": "inhaber", "inhaber": a, "warnung": None}
    if not a or _veraltet(a, now):
        if uebernehmen:
            a = _schreiben(store, me_id, me_name, rolle, now.isoformat(timespec="seconds"), now)
            if store.system(WUNSCH).exists():
                try:
                    store.system(WUNSCH).unlink()
                except OSError:
                    pass
        return {"darf": True, "grund": "uebernommen", "inhaber": a, "warnung": None}
    # fresh badge of another device
    warnung = None
    if rolle == "haupt":
        if a.get("rolle") == "auto":
            if uebernehmen:
                w = read_json(store.system(WUNSCH), None)
                if not (isinstance(w, dict) and w.get("geraet_id") == me_id and not _veraltet({"zuletzt": w.get("zeit")}, now)):
                    write_json(store.system(WUNSCH), {"geraet_id": me_id, "geraet": me_name, "zeit": now.isoformat(timespec="seconds")})
            return {"darf": False, "grund": "wartet_auf_uebergabe", "inhaber": a, "warnung": None}
        warnung = (f"Zwei Geräte sind als Hauptgerät eingestellt: dieses und „{a.get('geraet')}“. "
                   f"Nur „{a.get('geraet')}“ schreibt; dieses Gerät liest nur.")
    return {"darf": False, "grund": "anderes_geraet", "inhaber": a, "warnung": warnung}
