<img src="syllaai/assets/icon.png" alt="Mr. Mackey logo" width="96" align="right">

# Mr. Mackey

_Personal study assistant on top of Canvas (formerly **SyllaAI**; technical names – package `syllaai`, data folder `SyllaAI`, command `syllaai` – stay for now, see #9)._

Personal study assistant on your university's Canvas data. The program fetches, stores, calculates and shows
(the "body"); **your own Claude Code** reads and understands (the "head" – your own subscription, bring your own AI).
Everything stays on your computer: the dashboard runs on `http://127.0.0.1:8765` (this computer only, never the network).

## What you need
- macOS 12+ or Windows 10/11
- Python 3.9 or newer (the installer checks and helps)
- Claude Code, logged in with your Claude subscription:
  macOS `curl -fsSL https://claude.ai/install.sh | bash` · Windows (PowerShell) `irm https://claude.ai/install.ps1 | iex`,
  then run `claude` once and log in (`/login`)
- a Canvas access token: Canvas → Account → Settings → "+ New Access Token" (the setup shows the exact link;
  Mr. Mackey renews it automatically before it expires)

## Install (about 10 minutes)
Download **SyllaAI.zip** from the [latest release](https://github.com/tiban-lux/mr-mackey/releases/latest), then:

| | |
|---|---|
| **macOS** | unzip → open Terminal → `bash ~/Downloads/SyllaAI/install_mac.sh` (drag the file into the Terminal window) |
| **Windows** | unzip → double-click `install_windows.cmd` |

macOS in one step (Terminal):
```
curl -fsSL -o ~/Downloads/SyllaAI.zip https://github.com/tiban-lux/mr-mackey/releases/latest/download/SyllaAI.zip && unzip -oq ~/Downloads/SyllaAI.zip -d ~/Downloads && bash ~/Downloads/SyllaAI/install_mac.sh
```

The installer:
1. checks Python + Claude Code
2. installs into `~/.syllaai` (own Python environment – nothing else on your system is changed)
3. runs the setup (≈5 min): language(s), data folder, Canvas token, optional: your own uni folder, briefing channel
4. schedules the hourly run (7–22 h) and the background service (starts at login), creates the **Mr. Mackey** desktop icon
5. starts the first run in the background (20–60 min the first time) – the app shows "preparing your data" meanwhile

**Update (macOS + Windows):** automatic. The app looks for a new [release](https://github.com/tiban-lux/mr-mackey/releases) every
6 hours, verifies the download (SHA-256), test-starts the new code and only then replaces the old one – a broken update
is never installed. Right now: `syllaai update`. Switch off: `"update_quelle": "aus"` under `extra` in `~/.syllaai/config.json`.
Windows versions before 0.7.0 cannot update themselves: download the new release once and run the installer again
(settings and data are kept). **Uninstall:** `syllaai uninstall` (your data folder is kept).

**Your own logo (this device only):** put a `logo.svg` or `logo.png` (square) into `~/.syllaai/` – the app shows it in
the sidebar and as tab / window icon, and at the next app start it becomes the Desktop / app icon. The file stays on
your computer. In an SVG, an element with `class="hemd" fill="#rrggbb"` takes the accent colour you pick in the app.
In a PNG the shirt is found by its colour (one strong colour at the bottom of the picture): in the app it takes the
accent colour too, the app icon wears it in red. Remove the file to get the default logo back.

## Several of your own devices
Put the data folder in a cloud folder (iCloud Drive / OneDrive) and install on each device. A device that finds an
existing data folder can **join** (runs too, devices take turns: Windows at :05, Mac at :35, a device skips if another
one ran in the last 45 min) or be **view-only**. A lock prevents two runs at the same time; paths are stored relative
(Windows ↔ Mac). Cloud conflict copies ("state 2.json") are repaired automatically before every run.
**macOS + iCloud Drive (tested 22.11.):** macOS does not let background jobs open files in iCloud Drive (not even with
Full Disk Access). A Mac whose data folder is in iCloud therefore gets no background jobs: Mr. Mackey works when you open
it, updates come from your other device (or `syllaai run` in the Terminal). A Mac as the only device → use a local
folder (default `~/SyllaAI`), then everything runs in the background.
The setup asks for the **full path** of the data folder (drag the folder into the Terminal window).

## Commands (Terminal)
| Command | What happens |
|---|---|
| `syllaai app` | open the app (dashboard, learning, ✓/✕) |
| `syllaai run` | full run now: Canvas → files as text → filter → **AI** → calculate → dashboard |
| `syllaai status` | version, device, role, Claude Code, failed AI steps |
| `syllaai doctor` | checks Canvas access, Claude Code (found + logged in), the data folder, the last run and what is not read yet – with what to do for each point |
| `syllaai update` | look for a new version now and install it |
| `syllaai ki --plan` | what the AI would do next (no call) |
| `syllaai eval` | check what Mr. Mackey shows against your own confirmed test cases: hit rate in % + list of errors (no AI, no Canvas call) |
| `syllaai setup` | setup again / add a device |
| `syllaai uninstall` | remove Mr. Mackey from this computer (data kept) |


Mr. Mackey uses your own Claude plan. To keep a small plan usable it works at most 90 minutes of AI time per day
(setting `ki_tagesgrenze_minuten`) and pauses two hours after a usage limit. The first reading of all courses can
therefore take two days.

## Something is wrong?
| Symptom | Fix |
|---|---|
| App window says "Connection to Mr. Mackey lost" | double-click the Mr. Mackey icon (starts the service again) |
| "preparing your data" for more than 1 hour | `syllaai status` – it names the failing step; log: `~/.syllaai/lauf.log` |
| AI steps fail: "nicht_angemeldet" | run `claude` once and log in again |
| AI steps fail: "limit" | your Claude usage limit is reached – Mr. Mackey continues automatically in a later run |
| Canvas error 401 | token expired/revoked → `syllaai setup` (new token) |
| Page could not be built | details in `~/.syllaai/app_fehler.log` |

## Privacy
Canvas is read; Mr. Mackey writes only two things there, both your own: entries in your **personal** Canvas calendar
(exams, important notices) and the renewal of your own access token. Nothing is ever submitted, posted or sent to
teachers or classmates. The token stays on this computer (`~/.canvas_token`, never in the data folder).
Claude gets read-only tools (mostly only `Read`) and only for the data folder. Briefings go only to your own channels.

## Checking Mr. Mackey against the truth (`syllaai eval`)
Mr. Mackey reads syllabi and messages with AI – it can be wrong. The eval tells you how often.
- The test cases are **your** confirmed answers (deadlines, exam dates, announcements): `_system/eval_faelle.json` in your
  data folder. They contain your course data, so they never leave your folder and are not part of this repository.
- `syllaai eval` compares them with what the dashboard and the briefing currently show (including your ✓/✕ marks) and
  prints the hit rate and every wrong answer with "right / Mr. Mackey says / problem". Exit code 1 while a case fails.
- Case types: `frist`, `pruefung`, `ankuendigung`, `hinweis`, `warnung`, `note`, `aufgabentext` – fields are described at
  the top of `syllaai/eval.py`. Add a case whenever you catch a mistake; it then stays caught.

## For developers
Code: `syllaai/` · tests: `python -m unittest discover -s tests` (fake Claude, no subscription needed).
Logo: one drawing, `syllaai/assets/logo.svg` (glasses and a tie; the page colours the tie with the accent colour); after changing it
run `python logo_bauen.py` to rebuild `icon.png` / `icon.ico`.
AI pipeline (`ki.py`): inputs fingerprinted (unchanged = no new call) · JSON schema enforced + checked in Python ·
invalid answers never overwrite good data · hand-made data is adopted, not overwritten · error kinds: not installed /
not logged in / limit / overloaded (waits + retries) / too large / invalid · log `_system/ki_log.jsonl`.
Content written by the AI in the main language is translated once into the other chosen languages
(`_system/inhalt_<lang>.json`, `inhalt.py`); ✓/✕ keys stay on the original text.
