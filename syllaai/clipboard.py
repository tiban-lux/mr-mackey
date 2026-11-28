"""System clipboard (macOS + Windows) – used to paste the WhatsApp briefing in one piece.

Typing or script-inserting multi-line text into WhatsApp Web lost line breaks and duplicated text (issue #12).
Pasting from the clipboard keeps the formatting. The user's own clipboard is saved before and restored after.
"""
from __future__ import annotations

import os
import subprocess
import sys

_UTF8_ENV = {**os.environ, "LANG": "en_US.UTF-8"}
_PS = ["powershell", "-NoProfile", "-NonInteractive", "-Command"]


def available() -> bool:
    return sys.platform in ("darwin", "win32")


def paste_key() -> str:
    return "Cmd+V" if sys.platform == "darwin" else "Ctrl+V"


def select_all_key() -> str:
    return "Cmd+A" if sys.platform == "darwin" else "Ctrl+A"


def get_text() -> str | None:
    """Current clipboard text, or None if it cannot be read (then nothing is restored later)."""
    try:
        if sys.platform == "darwin":
            r = subprocess.run(["pbpaste"], capture_output=True, timeout=10, env=_UTF8_ENV)
            return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None
        if sys.platform == "win32":
            r = subprocess.run(_PS + ["[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"],
                               capture_output=True, timeout=15)
            return r.stdout.decode("utf-8", "replace").rstrip("\r\n") if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def set_text(text: str) -> bool:
    """Put text on the clipboard. True only if a read-back returns the same text (line endings normalised)."""
    try:
        if sys.platform == "darwin":
            r = subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=10, env=_UTF8_ENV)
        elif sys.platform == "win32":
            r = subprocess.run(_PS + ["[Console]::InputEncoding=[Text.Encoding]::UTF8; "
                                      "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
                               input=text.encode("utf-8"), timeout=15)
        else:
            return False
    except (OSError, subprocess.SubprocessError):
        return False
    if r.returncode != 0:
        return False
    back = get_text()
    return back is not None and _norm(back) == _norm(text)


def _norm(s: str) -> str:
    return s.replace("\r\n", "\n").strip()
