#!/bin/bash
# Mr. Mackey (formerly SyllaAI) – installer for macOS.   Start:  bash install_mac.sh
# Creates ~/.syllaai/{code,venv,bin}, runs the setup, schedules the hourly run + the background service (launchd),
# puts "Mr. Mackey" on the Desktop (link to ~/Applications/SyllaAI.app – the bundle path stays, macOS Full Disk Access is bound to it). Running it again = update (settings and data are kept).
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
HOME_APP="$HOME/.syllaai"
LABEL="com.syllaai.run"

say() { printf "\n\033[1m%s\033[0m\n" "$1"; }
fail() { printf "\n\033[31m✗ %s\033[0m\n" "$1"; exit 1; }

say "Mr. Mackey – installation"

# 1) Python 3.9+ -------------------------------------------------------------------------------
PY="$(command -v python3 || true)"
if [ -z "$PY" ] || ! "$PY" -c 'import sys' >/dev/null 2>&1; then
  echo "Python 3 is missing. macOS will offer the 'Command Line Tools' now – install them, then start this script again."
  xcode-select --install >/dev/null 2>&1 || true
  exit 1
fi
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' || fail "Python is too old (3.9 or newer needed). Fix: install from https://www.python.org/downloads/"
echo "✓ Python: $("$PY" --version)"

# 2) Claude Code -------------------------------------------------------------------------------
CLAUDE="$(command -v claude || true)"
for p in "$HOME/.local/bin/claude" "$HOME/.claude/local/claude" /opt/homebrew/bin/claude /usr/local/bin/claude; do
  [ -z "$CLAUDE" ] && [ -x "$p" ] && CLAUDE="$p"
done
if [ -z "$CLAUDE" ]; then
  echo "! Claude Code not found. Install:  curl -fsSL https://claude.ai/install.sh | bash"
  echo "  then start 'claude' in the Terminal and log in (/login). Mr. Mackey runs without it, but understands nothing."
else
  echo "✓ Claude Code: $CLAUDE"
fi

# 3) Program + own Python environment ------------------------------------------------------------
mkdir -p "$HOME_APP/bin"
rm -rf "$HOME_APP/code.new" && mkdir -p "$HOME_APP/code.new"
cp -R "$SRC/syllaai" "$HOME_APP/code.new/"
cp "$SRC/requirements.txt" "$HOME_APP/code.new/"
find "$HOME_APP/code.new" -name "__pycache__" -type d -prune -exec rm -rf {} +
rm -rf "$HOME_APP/code" && mv "$HOME_APP/code.new" "$HOME_APP/code"
if [ ! -x "$HOME_APP/venv/bin/python" ]; then "$PY" -m venv "$HOME_APP/venv"; fi
"$HOME_APP/venv/bin/python" -m pip install --quiet --upgrade pip
"$HOME_APP/venv/bin/python" -m pip install --quiet -r "$HOME_APP/code/requirements.txt" || fail "Packages could not be installed (internet connection?)."
echo "✓ Program installed: $HOME_APP"

# command 'syllaai' (PATH also for Claude Code when started in the background)
cat > "$HOME_APP/bin/syllaai" <<EOF
#!/bin/bash
export PATH="\$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:\$PATH"
export PYTHONIOENCODING=utf-8
${CLAUDE:+export SYLLAAI_CLAUDE="$CLAUDE"}
cd "$HOME_APP/code" && exec "$HOME_APP/venv/bin/python" -m syllaai "\$@"
EOF
chmod +x "$HOME_APP/bin/syllaai"
# 'syllaai' available everywhere in the Terminal (zsh = macOS default)
for rc in "$HOME/.zshrc" "$HOME/.bash_profile"; do
  [ -f "$rc" ] || [ "$rc" = "$HOME/.zshrc" ] || continue
  grep -q '.syllaai/bin' "$rc" 2>/dev/null || echo 'export PATH="$HOME/.syllaai/bin:$PATH"   # SyllaAI' >> "$rc"
done

# 4) Setup (interactive) -------------------------------------------------------------------------
if [ ! -f "$HOME_APP/config.json" ]; then
  say "Setup – about 5 minutes"
  "$HOME_APP/bin/syllaai" setup
else
  echo "✓ Already set up ($HOME_APP/config.json) – setup skipped. Run again: syllaai setup"
fi
[ -f "$HOME_APP/config.json" ] || fail "Setup was not finished – start this script again."

cfgval() { "$HOME_APP/venv/bin/python" -c "import json,sys;c=json.load(open('$HOME_APP/config.json'));print(c.get('extra',{}).get('rolle','haupt') if sys.argv[1]=='rolle' else c.get(sys.argv[1],''))" "$1"; }
ROLE="$(cfgval rolle)"
DATA_DIR="$(cfgval data_dir)"

# 4b) Claude Code really there AND logged in? (not on a view-only device) -------------------------------
# Before, the installer only warned and went on: the dashboard came up, but nothing was ever understood.
if [ "$ROLE" != "zweit" ]; then
  while ! "$HOME_APP/bin/syllaai" doctor --claude; do
    echo
    echo "  Without Claude Code, Mr. Mackey shows your Canvas data but understands nothing"
    echo "  (no course rules, no study cards, no group projects)."
    if [ -n "${SYLLAAI_NOPAUSE:-}" ] || [ ! -t 0 ]; then
      echo "  Fix it later and check with: syllaai doctor"
      break
    fi
    echo "  Open a SECOND Terminal window, do the step above there, then come back to this window."
    printf "  Press Enter to check again - or type s and Enter to go on without Claude: "
    read -r ANS || ANS="s"
    if [ "$ANS" = "s" ] || [ "$ANS" = "S" ]; then break; fi
  done
fi

mkdir -p "$HOME/Library/LaunchAgents"
LABEL_D="com.syllaai.dienst"
uninstall_job() { launchctl bootout "gui/$(id -u)/$1" >/dev/null 2>&1 || true; rm -f "$HOME/Library/LaunchAgents/$1.plist"; }

# launchd starts the REAL Python (inside Python.app), not the venv stub or this bash wrapper: macOS privacy (TCC)
# checks the started program, so "Full Disk Access" can be given to exactly one app (Mac test 22.11.).
# __PYVENV_LAUNCHER__ makes it use the packages of our venv.
PYAPP="$("$HOME_APP/venv/bin/python" -c 'import sys,os;p=os.path.join(sys.base_prefix,"Resources","Python.app","Contents","MacOS","Python");print(p if os.path.isfile(p) else "")')"
write_job() {   # $1 label  $2 command  $3 log  $4 schedule/keepalive XML
  local PL="$HOME/Library/LaunchAgents/$1.plist" PROG
  if [ -n "$PYAPP" ]; then
    PROG="<string>$PYAPP</string><string>-m</string><string>syllaai</string><string>$2</string>"
  else
    PROG="<string>$HOME_APP/venv/bin/python</string><string>-m</string><string>syllaai</string><string>$2</string>"
  fi
  {
    echo '<?xml version="1.0" encoding="UTF-8"?>'
    echo '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
    echo '<plist version="1.0"><dict>'
    echo "  <key>Label</key><string>$1</string>"
    echo "  <key>ProgramArguments</key><array>$PROG</array>"
    echo "  <key>WorkingDirectory</key><string>$HOME_APP/code</string>"
    echo '  <key>EnvironmentVariables</key><dict>'
    echo "    <key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>"
    echo '    <key>PYTHONIOENCODING</key><string>utf-8</string>'
    [ -n "$PYAPP" ] && echo "    <key>__PYVENV_LAUNCHER__</key><string>$HOME_APP/venv/bin/python</string>"
    [ -n "$CLAUDE" ] && echo "    <key>SYLLAAI_CLAUDE</key><string>$CLAUDE</string>"
    echo '  </dict>'
    echo "$4"
    echo "  <key>StandardOutPath</key><string>$3</string>"
    echo "  <key>StandardErrorPath</key><string>$3</string>"
    echo '</dict></plist>'
  } > "$PL"
  launchctl bootout "gui/$(id -u)/$1" >/dev/null 2>&1 || true
  launchctl bootstrap "gui/$(id -u)" "$PL"
}

case "$DATA_DIR" in
  *"/Library/Mobile Documents/"*|*"/Library/CloudStorage/"*) IN_CLOUD=1 ;;
  *) IN_CLOUD=0 ;;
esac

if [ "$IN_CLOUD" = 1 ]; then
  # Mac test 22.11.: background jobs (launchd) cannot OPEN files in iCloud Drive ("Resource deadlock avoided",
  # 639 of 644 files) – not even with Full Disk Access. Opened as an app everything works.
  uninstall_job "$LABEL"; uninstall_job "$LABEL_D"
  say "Your data folder is in iCloud Drive."
  echo "  macOS does not let background jobs open files there. So on this Mac:"
  echo "  - Mr. Mackey works when you open it (double-click Mr. Mackey on the Desktop)."
  echo "  - Canvas + AI updates come from your other device (Windows PC), or: Terminal → syllaai run"
  echo "  - If this is your only device: run the installer again and choose a local folder (e.g. $HOME/SyllaAI)."
else
  # 5) Hourly run 7:35–22:35 (not on a view-only device)
  if [ "$ROLE" != "zweit" ]; then
    SCHED='  <key>StartCalendarInterval</key><array>'
    for h in $(seq 7 22); do SCHED="$SCHED<dict><key>Hour</key><integer>$h</integer><key>Minute</key><integer>35</integer></dict>"; done
    write_job "$LABEL" run "$HOME_APP/lauf.log" "$SCHED</array>"
    echo "✓ Hourly run scheduled (7:35–22:35; a Windows PC runs at :05, so devices take turns; log: $HOME_APP/lauf.log)"
  else
    uninstall_job "$LABEL"
    echo "✓ View-only device: no own run (the main device fetches Canvas + runs the AI)"
  fi
  # 6) Background service: keeps the dashboard ready, starts at login, restarts after updates/crashes
  write_job "$LABEL_D" dienst "$HOME_APP/dienst-launchd.log" '  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>10</integer>'
  echo "✓ Background service running (starts automatically at login)"
fi

# 7) App (bundle ~/Applications/SyllaAI.app – path kept for Full Disk Access) + Desktop link "Mr. Mackey" ------------------------------------------
APPDIR="$HOME/Applications/SyllaAI.app"
mkdir -p "$HOME/Applications"
rm -rf "$APPDIR"
osacompile -o "$APPDIR" -e "do shell script \"'$HOME_APP/bin/syllaai' app > /dev/null 2>&1 &\"" >/dev/null
if [ -f "$SRC/syllaai/assets/icon.png" ]; then
  ICONSET="$(mktemp -d)/SyllaAI.iconset"; mkdir -p "$ICONSET"
  for s in 16 32 64 128 256 512; do sips -z $s $s "$SRC/syllaai/assets/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null 2>&1; done
  iconutil -c icns "$ICONSET" -o "$APPDIR/Contents/Resources/applet.icns" >/dev/null 2>&1 || true
  touch "$APPDIR"
fi
# osacompile names Apple's own script icon in Info.plist (CFBundleIconName -> Assets.car); macOS prefers it over
# applet.icns, so the app showed the grey script icon. Without the entry our icon is used.
plutil -remove CFBundleIconName "$APPDIR/Contents/Info.plist" >/dev/null 2>&1 || true
touch "$APPDIR"
ln -sfn "$APPDIR" "$HOME/Desktop/Mr. Mackey"
# Launcher "Mr. Mackey.app": Spotlight only finds apps by bundle name, and the real bundle must keep its path (see above).
# It opens the real bundle through LaunchServices, so the privacy permissions stay with SyllaAI.app.
LAUNCHER="$HOME/Applications/Mr. Mackey.app"
rm -rf "$LAUNCHER"
osacompile -o "$LAUNCHER" -e "do shell script \"open '$APPDIR'\"" >/dev/null 2>&1 || true
if [ -d "$LAUNCHER" ] && [ -f "$APPDIR/Contents/Resources/applet.icns" ]; then
  cp "$APPDIR/Contents/Resources/applet.icns" "$LAUNCHER/Contents/Resources/applet.icns"
  plutil -remove CFBundleIconName "$LAUNCHER/Contents/Info.plist" >/dev/null 2>&1 || true
  touch "$LAUNCHER"
fi
[ -L "$HOME/Desktop/SyllaAI" ] && rm -f "$HOME/Desktop/SyllaAI"     # old link name (only if it is a link)
rm -f "$HOME/Desktop/SyllaAI.command"
echo "✓ App: Desktop → Mr. Mackey (double-click)"

# 8) First run – really in the background (closing the Terminal does not stop it) --------------------------
if [ "$ROLE" != "zweit" ] && [ ! -f "$HOME_APP/.erster_lauf" ]; then
  touch "$HOME_APP/.erster_lauf"
  nohup "$HOME_APP/bin/syllaai" run --ki-minuten 60 >> "$HOME_APP/lauf.log" 2>&1 &
  disown || true
  say "First run started in the background: Canvas + Claude read all your courses (20–60 min the first time)."
  echo "  The app shows 'preparing your data' until then and refreshes by itself. Progress: syllaai status"
fi
sleep 3
"$HOME_APP/bin/syllaai" app >/dev/null 2>&1 &
say "Done. Mr. Mackey opens now – later: double-click Mr. Mackey on the Desktop. You can close this Terminal window."
