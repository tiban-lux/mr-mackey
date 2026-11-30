"""Build the release package SyllaAI.zip – only after every check passed.

    python paket_bauen.py [target folder]      (default: dist/ in the repo; also writes SyllaAI.zip.sha256)

Checks: unit tests · Python 3.9 syntax (Mac) · page script syntax (node, inside the tests) · bash -n install_mac.sh ·
PowerShell parser for install_windows.ps1 · line endings (.sh/.py LF, .ps1/.cmd CRLF – normalised in the zip) ·
.ps1 pure ASCII (Windows PowerShell 5.1 reads BOM-less files as ANSI) · no __pycache__, no logs, no data, no tokens.
"""
from __future__ import annotations

import ast
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FILES = ["install_mac.sh", "install_windows.cmd", "install_windows.ps1", "requirements.txt", "README.md"]
DIRS = ["syllaai", "tests"]
CRLF = {".ps1", ".cmd"}


def fail(msg: str) -> None:
    print("✗ " + msg)
    sys.exit(1)


def check() -> None:
    import re
    # iCloud renames a file it considers conflicting to "name 2.ext" – the original may then be missing
    conflicts = [p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*") if re.search(r" [2-9]\.\w+$", p.name)
                 and "__pycache__" not in p.parts]
    missing = [f for f in FILES if not (ROOT / f).exists()]
    if conflicts or missing:
        fail(f"cloud sync conflict – conflict copies: {conflicts} · missing: {missing}")
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        fail("tests:\n" + r.stderr[-2000:])
    print("✓ tests: " + r.stderr.strip().splitlines()[-1])
    for f in sorted((ROOT / "syllaai").glob("*.py")):
        try:
            ast.parse(f.read_text(encoding="utf-8"), feature_version=(3, 9))
        except SyntaxError as e:
            fail(f"Python 3.9: {f.name}: {e}")
    print("✓ Python 3.9 syntax")
    bash = shutil.which("bash")
    if bash:
        tmp = ROOT / ".install_mac_lf.sh"
        tmp.write_bytes((ROOT / "install_mac.sh").read_bytes().replace(b"\r\n", b"\n"))
        r = subprocess.run([bash, "-n", tmp.name], cwd=ROOT, capture_output=True, text=True)
        tmp.unlink()
        if r.returncode:
            fail("install_mac.sh: " + r.stderr)
        print("✓ install_mac.sh syntax")
    ps1 = (ROOT / "install_windows.ps1").read_bytes()
    if any(b > 127 for b in ps1):
        fail("install_windows.ps1 contains non-ASCII characters")
    if shutil.which("powershell"):
        cmd = ("$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
               f"'{ROOT / 'install_windows.ps1'}',[ref]$null,[ref]$e); if($e){{$e|%{{$_.Message}}; exit 1}}")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True)
        if r.returncode:
            fail("install_windows.ps1: " + r.stdout)
        print("✓ install_windows.ps1 syntax + ASCII")


def build(target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    out = target / "SyllaAI.zip"
    tmp = out.with_suffix(".zip.tmp")
    n = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        paths = [ROOT / f for f in FILES] + [p for d in DIRS for p in sorted((ROOT / d).rglob("*")) if p.is_file()]
        for p in paths:
            rel = p.relative_to(ROOT)
            if "__pycache__" in rel.parts or p.suffix in (".pyc", ".log", ".tmp") or p.name.startswith("."):
                continue
            data = p.read_bytes()
            if p.suffix in (".sh", ".py", ".md", ".txt", ".html", ".json", ".svg"):
                data = data.replace(b"\r\n", b"\n")                  # Mac/Linux: LF
            elif p.suffix in CRLF:
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            info = zipfile.ZipInfo("SyllaAI/" + rel.as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = (0o755 if p.suffix == ".sh" else 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
            n += 1
    tmp.replace(out)
    with zipfile.ZipFile(out) as z:
        sh = z.read("SyllaAI/install_mac.sh")
        if b"\r" in sh:
            fail("install_mac.sh in the zip still has CR")
        bad = [x for x in z.namelist() if "token" in x.lower() and not x.endswith("token_renew.py")]
        if bad:
            fail(f"suspicious files in the zip: {bad}")
    import hashlib
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    (target / "SyllaAI.zip.sha256").write_bytes(f"{sha}  SyllaAI.zip\n".encode())   # release asset: the updater verifies it
    print(f"✓ {out}  ({n} files, {out.stat().st_size // 1024} KB)  sha256 {sha[:12]}…")
    return out


if __name__ == "__main__":
    check()
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist")
