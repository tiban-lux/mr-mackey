"""`syllaai uninstall` – removes everything the installer added; the data folder (your courses, ✓, learning
progress, briefings) is KEPT unless you delete it yourself.

Removed: hourly run + background service (Windows Task Scheduler / macOS launchd), desktop icon / app,
the SyllaAI block in ~/.claude/CLAUDE.md and the read permission for the data folder in ~/.claude/settings.json.
The program folder (~/.syllaai) is removed last (Windows: by a small helper after this process has ended).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import config as cfgmod
from .setup_wizard import POINTER_END, POINTER_START



def remove_desktop_links(desktop: Path) -> list[str]:
    """macOS: remove only OUR Desktop links (current + old name). A real file or folder with that name
    belongs to the user and is never touched (the old code deleted a real "SyllaAI" folder with rmtree)."""
    done = []
    for name in ("Mr. Mackey", "SyllaAI"):
        p = desktop / name
        if p.is_symlink():
            p.unlink()
            done.append(f"{p} removed")
    return done

def _claude_pointer_remove(data_dir: str | None) -> list[str]:
    done = []
    p = Path.home() / ".claude" / "CLAUDE.md"
    if p.exists():
        t = p.read_text(encoding="utf-8")
        if POINTER_START in t and POINTER_END in t:
            t = t.split(POINTER_START)[0].rstrip() + t.split(POINTER_END, 1)[1]
            p.write_text(t.strip() + "\n" if t.strip() else "", encoding="utf-8")
            done.append("~/.claude/CLAUDE.md: Mr. Mackey block removed")
    sp = Path.home() / ".claude" / "settings.json"
    if data_dir and sp.exists():
        try:
            cfg = json.loads(sp.read_text(encoding="utf-8"))
            perm = cfg.get("permissions") or {}
            rule = "Read(//" + str(data_dir).replace("\\", "/").lstrip("/") + "/**)"
            before = json.dumps(perm, sort_keys=True)
            if isinstance(perm.get("additionalDirectories"), list):
                perm["additionalDirectories"] = [d for d in perm["additionalDirectories"] if d != str(data_dir)]
            if isinstance(perm.get("allow"), list):
                perm["allow"] = [r for r in perm["allow"] if r != rule]
            if json.dumps(perm, sort_keys=True) != before:
                tmp = sp.with_name("settings.json.tmp")
                tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, sp)
                done.append("~/.claude/settings.json: read permission removed (other settings untouched)")
        except (ValueError, OSError) as e:
            done.append(f"~/.claude/settings.json not changed: {e}")
    return done


def run(yes: bool = False) -> int:
    home = cfgmod.CONFIG_DIR
    data_dir = None
    try:
        data_dir = json.loads((home / "config.json").read_text(encoding="utf-8")).get("data_dir")
    except (OSError, ValueError):
        pass
    print("Mr. Mackey – uninstall")
    print(f"  Program folder: {home}")
    print(f"  Data folder (KEPT): {data_dir or '–'}")
    if not yes and input("Remove Mr. Mackey from this computer? (y/n) ").strip().lower() not in ("y", "yes", "j", "ja"):
        print("Cancelled.")
        return 1
    done: list[str] = []
    if os.name == "nt":
        for task in ("SyllaAI Lauf", "SyllaAI Dienst"):
            subprocess.run(["schtasks", "/End", "/TN", task], capture_output=True)
            r = subprocess.run(["schtasks", "/Delete", "/TN", task, "/F"], capture_output=True)
            if r.returncode == 0:
                done.append(f"Task Scheduler: '{task}' removed")
        desk = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
        try:
            import ctypes.wintypes
            buf = ctypes.create_unicode_buffer(260)
            ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)   # real Desktop (also OneDrive)
            desk = Path(buf.value)
        except Exception:
            pass
        for name in ("Mr. Mackey.lnk", "SyllaAI.lnk"):                       # current + old shortcut name
            lnk = desk / name
            if lnk.is_file():
                lnk.unlink()
                done.append(f"Desktop icon {name} removed")
    elif sys.platform == "darwin":
        uid = os.getuid()
        for label in ("com.syllaai.run", "com.syllaai.dienst"):
            subprocess.run(["launchctl", "bootout", f"gui/{uid}/{label}"], capture_output=True)
            pl = Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
            if pl.exists():
                pl.unlink()
                done.append(f"launchd: {label} removed")
        done += remove_desktop_links(Path.home() / "Desktop")
        for p in (Path.home() / "Applications" / "Mr. Mackey.app", Path.home() / "Applications" / "SyllaAI.app"):
            if p.is_symlink() or p.is_file():
                p.unlink()
                done.append(f"{p} removed")
            elif p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
                done.append(f"{p} removed")
        for rc in (Path.home() / ".zshrc", Path.home() / ".bash_profile"):
            if rc.exists():
                lines = rc.read_text(encoding="utf-8").splitlines(keepends=True)
                keep = [l for l in lines if "# SyllaAI" not in l]
                if len(keep) != len(lines):
                    rc.write_text("".join(keep), encoding="utf-8")
                    done.append(f"{rc.name}: PATH entry removed")
    done += _claude_pointer_remove(data_dir)
    for d in done:
        print("  ✓ " + d)
    # program folder last: this very process may run from it
    if os.name == "nt":
        bat = Path(os.environ.get("TEMP", str(Path.home()))) / "syllaai_remove.cmd"
        bat.write_text(f'@echo off\r\ntimeout /t 5 /nobreak >nul\r\nrmdir /s /q "{home}"\r\ndel "%~f0"\r\n', encoding="utf-8")
        subprocess.Popen(["cmd", "/c", str(bat)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                         | getattr(subprocess, "DETACHED_PROCESS", 0))
        print(f"  ✓ Program folder {home} is removed in a few seconds")
        print("  (Remove '…\\.syllaai\\bin' from your user PATH if you like – it is harmless.)")
    else:
        shutil.rmtree(home, ignore_errors=True)
        print(f"  ✓ Program folder {home} removed")
    if data_dir:
        print(f"\nYour data is still in {data_dir} – delete that folder yourself if you no longer need it.")
    return 0
