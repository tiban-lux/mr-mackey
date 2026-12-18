# Changelog

All notable changes to Mr. Mackey (formerly SyllaAI). Format: [Keep a Changelog](https://keepachangelog.com/), versions: [SemVer](https://semver.org/).

## [Unreleased]

## [0.9.4] – 2026-12-18
### Added
- **Correct a grade by hand.** `4_student/noten_korrektur.json` fixes known Canvas typos (for example a midterm
  entered as 45/60 instead of 45/50): `{"<assignment id>": {"von": …, "punkte": …, "grund": …}}`. Corrected items are
  marked in the grade calculator.
### Fixed
- **Removal line read too low.** A syllabus with absence steps "15/20/25/30/40 %" was read as removal at 20 %; the
  last step (40 %) is now the removal line.
- **Pass minimum read from the wrong number.** In a sentence with a weight and a minimum ("30 % … minimum 50 %"), the
  first percentage was taken; now the number next to minimum/mindestens/at least wins.

## [0.9.3] – 2026-12-13
### Fixed
- **Hundreds of duplicate files in iCloud ("lage 6.json", "ki_state 9.json").** On 12/12 the iCloud client on the
  Windows PC got stuck (crashed twice while syncing thousands of other files). From then on every file the PC wrote
  came back as a conflict copy, and Mr. Mackey renamed the copies back every 5 minutes – which made iCloud create the
  next copy. 85 copies on 12/12, 341 on 13/12 until noon.
### Added
- **One writer per data folder.** The writing device holds a badge (`_system/schreiber.json`). Runs, the refresh
  button and the healing of sync conflicts only happen there; every other device only reads. "auto" never takes the
  badge while another device holds it; a "haupt" device gets it from an "auto" holder by hand-over, never at the same
  time. Two devices set to "haupt": only the holder writes, the page says so.
- **Sync-jam brake.** More than 20 open copies, or more than 30 within 6 hours: nothing is renamed and no run writes
  until no new copy has appeared for 2 hours; then everything is healed once. Also protects the case where a stuck
  sync client hides the badge of the other device.
- **Warning** in the dashboard and the briefing when more than 5 duplicate files appear on one day.
- **Retention for `_system/_konflikte`:** program files 14 days and at most the newest 5 per file; the user's own
  content (erledigt, lernfortschritt, anwesenheit, handlungen, eigene_dateien, kursregeln, feedback, lernprofil,
  ableitungen, profil) 90 days, the newest 10 per file always stay.
### Changed
- Healing also knows the Windows names ("lage(1).json", "ki_state 6(1).json") and numbers from 10 up; real course
  files like "CEO Talks Posters (4).md" stay untouched. The user's own files and `ki_state.json` are merged instead of
  "newer wins": nothing that exists only in one version is lost.

## [0.9.2] – 2026-12-10
### Fixed
- **Absence: TA sessions of the new school calendar counted as class days.** Since 08/12 the LSB Planner writes
  "TA session: Microeconomics" into Canvas; only the old spelling "(TA Session) …" was known as optional. Three
  extra class days made the absence share look lower than it is (6.7 % instead of 8.3 %, one free day too many).
- **A presentation day of the exam schedule disappeared after a ✕ on the exam.** When the rules step lists the
  final twice (online exam and group presentation) and the user has dismissed "Final", the schedule entry was
  attached to the dismissed exam and shown nowhere. The exam stays hidden, the presentation day stays a date.

## [0.9.1] – 2026-12-07
### Changed
- **Mac: one app instead of two.** Spotlight showed "SyllaAI" and "Mr. Mackey"; the second one only opened the first
  and was the slower way in. "Mr. Mackey.app" now starts the program itself. Installs that update themselves are
  moved at app start: the new app is built, the Desktop link points at it, and the old "SyllaAI.app" is removed
  once the program runs from the new app (never while it may still run from the old one). macOS may ask once more
  for access to iCloud Drive, Documents or Desktop, now under the name "Mr. Mackey".
- The Mac installer no longer copies an icon file into the app after building it; the icon is set next to the app.

### Fixed
- Mac: a dashboard window that was minimised into the Dock comes back when the app is opened again.

## [0.9.0] – 2026-12-07
### Added
- **The school's exam schedule is its own source.** A schedule among the files of the info course ("… Exam and Final
  Assessments Schedule") is now read by the program itself, without AI: date, time, course and kind of every line, in
  both layouts (Word and PDF text), only the section of the user's own year group (derived from the settings or the
  course names). Courses are matched by name across spellings ("Organisation and Behaviour" = "Organization and
  Behavior"); an entry that fits no course, or two, is shown as an open question and never guessed. The result is kept
  in `2_hochschule/<Uni>/pruefungsplan.json`. Schedules of earlier exam periods are ignored.
- **Fixed order of sources for exams: exam schedule, then Canvas calendar, then syllabus.** Where they disagree on the
  day or the time, the higher source is shown and the difference is named on the overview and on the context page.
- **The kind of an entry counts.** "Exam" sets day and time of the exam. "Team Presentations" is a project date (or
  moves a final the syllabus describes as a group presentation). "online submission" becomes the deadline of the
  matching Canvas assignment. An exam of the syllabus that the schedule does not list for a course it does list is no
  longer shown as an exam "ca." the first exam day, but as a question: "not in the exam schedule, please confirm".
- Eval: case type `termin` and exam status `nicht_vorgesehen`.

### Fixed
- **Exam times from the Canvas calendar were one hour early** (two in summer): the rules step got the calendar in UTC.
  It now gets local time, and the time of an exam on a class day is taken from the calendar by the program.
- **Exam days counted as class days.** Once a school enters finals, final presentations or hand-in dates into the course
  calendars, every course had one day more, and "2 of 13 days missed" became "2 of 14". Such days are no class days.
- **The rules of every course were read again by the AI once a day** although nothing had changed (the stored syllabus
  carries the date of the day, and that date was part of the fingerprint). Each reading could name an exam a little
  differently or drop its time.
- A ✓/✕ on an exam is kept when the rules step spells the exam differently on a later reading ("Exam #2", "Exam 2").
- A project that hangs on an assignment handed in alone no longer shows the team of the course group.


## [0.8.2] – 2026-12-04
### Fixed
- **Mac: the Desktop link kept the icon of an older version.** The app itself was current, the link on the Desktop
  still showed the 0.7.0 drawing. After the icon is set, the app now makes its Desktop link again, so Finder reads
  the picture anew. Only the link "Mr. Mackey" that points at the app is touched.
- An icon that could not be set is written to the log instead of failing silently.
- **Setup: the folder question no longer points Mac users at iCloud.** It said "folder in iCloud or OneDrive", although
  on a Mac the suggested local folder is the right one (background runs cannot open files in iCloud Drive). It now
  says "Enter = suggested folder".
- **Setup: the notification question only offers what works.** It listed mail, teams and calendar, which were saved
  and then ignored. Now: `whatsapp` (needs Claude in Chrome) and `device` / `geraet` (notice on this computer).
  Old answers such as `phone` or `handy` are understood, unknown ones are named and skipped. Without Claude in
  Chrome the suggestion is the notice on this computer instead of WhatsApp, which could never arrive.

## [0.8.1] – 2026-12-01
### Fixed
- **Mac: 0.8.0 could lock the app out of its own data.** To show the app icon, 0.8.0 removed an entry from the app's
  `Info.plist`. That file is part of the app's signature; about an hour later macOS refused the app its files in
  iCloud Drive, Documents or Desktop ("Operation not permitted", the page could not be built, runs failed).
  0.8.1 puts the original file back at app start and never edits it again. The icon is now set as a Finder icon next
  to the signed files.

## [0.8.0] – 2026-12-01
### Added
- **Setup is visible**: the overview shows a box "Setup – 2 of 5 areas read" while Claude has not read everything yet
  (school calendar, course rules, group projects, study material, attendance), with the reason and what to do: Claude
  Code missing, not logged in, usage limit, run out of time, or simply still reading. The box follows the AI step by
  step and disappears when everything is read.
- **"Projects" and "Learn" stay in the menu** while they are not read yet and say so. Before, they were simply missing
  after the first run and nobody knew why. The Learn page lists per course why there is no material (no files in
  Canvas, no lecture slides recognised, slides without readable text).
- **Self-check** after every run: gaps that will not close by themselves are named on the overview, in the context page
  for Claude and once a week in the briefing – no school calendar, a course without syllabus, a group project that is
  only in the syllabus, a Canvas grade the grade calculator does not count, AI steps that failed three times. Each
  one can be ticked off.
- **`syllaai doctor`**: checks Canvas access, Claude Code (found and logged in), the data folder, the last run and what
  is not read yet – in plain sentences with what to do. Says so when a Mac with the data folder in iCloud Drive runs
  nothing by itself.
- **Own calendar file**: if no school calendar is found, put the file into `2_hochschule/<school>/kalender_eigen/`
  (the folder is created with a note); the next run reads it.

- **Chrome is opened by Mr. Mackey** (in the background) when a step needs it and it is closed: attendance (Roll Call),
  school mail, the WhatsApp briefing. The overview says so on that day.
  Switch off: `"chrome_selbst_oeffnen": false` under `technik` in the settings.
- **Protection for the Claude plan**: at most 90 minutes of AI work per day (`ki_tagesgrenze_minuten` in the settings;
  the rest continues the next day and the page says so), and after "usage limit reached" no new try for two hours.

### Changed
- **Attendance is read in one round per day** (a second one only if the first failed) instead of a new try every hour.
- Group projects are found by Canvas' own mark for group assignments, whatever the assignment is called. The same
  course with the same deadline day never becomes a second project card.
- "Not logged in" is double-checked with one tiny call before a whole run is stopped – a web page that says "login"
  in one step looked the same. An error without a known reason is shown with its original message.
- CI parses the Windows installer with the PowerShell parser.
- **Installers check Claude Code for real** (found *and* logged in) and offer to check again instead of printing a
  warning and going on.
- The school calendar is also found when its file has an unusual name (more names, then by content).
- Group projects that exist only as a graded part in the syllabus (no Canvas assignment) are found – only for courses
  that have no project yet.
- The refresh button gives the AI 30 instead of 10 minutes while the first reading is not finished.

### Fixed
- **Refresh during a running run did nothing and said nothing** (the first run of the installer, the hourly run or the
  other device held the lock). The button now says that a run is already working, and the page reloads when it is done.
- **Exam weeks were a fixed text** ("11–22 Jan") for every user; they now come from the user's own school calendar.
- A subject with "info" in its name ("Information Systems", "Business Informatics") was treated as the school's info
  course and got no rules, no study material and no projects.
- A Mac and a Windows PC of the same user redid the "recognise study material" step in turns: the file list was
  sorted differently on the two systems. (A Mac-only user gets this step redone once.)
- Notices in the "Important" box were tiny, grey and cut off after one line.
- **Mac: the app icon showed Apple's grey script icon** in Finder, on the Desktop and in Spotlight (the way it was
  done in 0.8.0 was wrong – see 0.8.1).

## [0.7.2] – 2026-12-01
### Added
- **Excused absences**: a missed day with a doctor's note can be recorded in `4_student/fehlzeit.json`
  (`{"kurse": {"<course id>": {"entschuldigt": 1, "text": "…"}}}`). Roll Call keeps counting the day, so the percentage
  stays – but a course that is above 15 % only because of excused days is shown as "at the limit" with the note
  "excused – professor decides" instead of red, in the app, the briefing and the context page. Above 40 % nothing is
  softened. The page applies the note itself, so it also shows when an older device wrote the data.

### Fixed
- A run for a given day (`today=`) used the real clock to decide whether an exam is over; tests with a fixed day
  started to fail once that day had passed.
- `syllaai eval`: a confirmed exam case is still found when the rules step names the exam a little differently
  ("Mid-Term" → "Mid-Term Assessment"); the kind and number of the exam decide.

## [0.7.1] – 2026-11-30
### Changed
- **New logo**: glasses and a tie instead of the drawn bust. The tie follows the accent colour you pick in the app;
  the app icon keeps the default red. An own logo (`logo.svg` / `logo.png`) still replaces it.

### Fixed
- **Briefing with two connected Chrome browsers** (e.g. Mac and PC): the WhatsApp step sent nothing because no browser
  was selected. It now takes the browser on this computer – and only that one.
- The notice after a failed WhatsApp briefing names the real reason. "Scan the QR code" is shown only when WhatsApp is
  really logged out.

## [0.7.0] – 2026-11-30
### Added
- **Logo**: Mr. Mackey now has a face – an own drawing (bust with glasses, shirt and tie) instead of the red "S" tile.
  One source file (`syllaai/assets/logo.svg`); `logo_bauen.py` builds `icon.png` (1024 px) and `icon.ico` (16–256 px)
  from it. It is used everywhere: sidebar of the app, tab / window / taskbar icon, Desktop shortcut (Windows), app bundle
  (macOS), Windows notifications, the "preparing your data" page and the README.
- **The shirt follows the accent colour**: pick red, blue, green, amber or white in the app and the shirt of the logo in
  the sidebar and in the tab / window icon changes with it. The icon files outside the app keep the default red.
- **Your own logo, on your device only**: a `logo.svg` or `logo.png` in `~/.syllaai/` replaces the logo in the app and
  the app icon (built from it, cached, rebuilt when the file changes). It is never synced or packaged. An SVG with
  script code is ignored; an SVG element `class="hemd"` follows the accent colour like the default shirt.
- **The shirt of an own picture changes colour too**: in a `logo.png` the shirt is found by its colour (one strong
  colour at the bottom of the picture). In the app it takes the accent colour – folds, collar and tie stay – and the
  app icon and Windows notifications show it in red. A picture without such a shirt stays as it is.
- **Self-update on Windows** (#1): Windows now updates like macOS – release check every 6 hours (or the package in
  your cloud folder), SHA-256 verified, test-started, then swapped; `syllaai update` does it right away. Nothing is
  swapped while the scheduled hourly run is busy, and if Windows will not let go of the program folder the old version
  stays and the next check tries again. A version before 0.7.0 still needs the installer once.
- The installed app icon follows updates: at app start the Desktop shortcut icon (Windows) / the app bundle icon
  (macOS) is replaced when the running version brings a new one – a self-update never runs the installer.

### Changed
- A package older than the installed version is never installed (the cloud package took a newer PC back).

### Fixed
- A failed swap during an update puts the old version back instead of leaving the device without a program.
- Test suite: the Desktop-link test is skipped on a Windows account that may not create symbolic links (it failed there
  and blocked `paket_bauen.py`).

## [0.6.0] – 2026-11-29
### Added
- **Grade calculator** ("What do I need in the final to pass / to reach grade X?"): per course from the Canvas weights
  (syllabus weights when Canvas has none), the released grades and the pass rules of the syllabus. Shows what is safe,
  what is still possible and the grade needed in any open part – with sliders for your own assumptions about the other
  parts. Unknown things are listed, never guessed: a grade that is marked but not released, a grade that belongs to an
  earlier hand-in, weights that do not add up, an exam the syllabus names without a weight, a pass rule that fits no part.
  New page per course (`Notenrechner` tab), new cards on the grades page, ranges in the overview, and one sentence per
  course on the context page for the user's Claude. No AI call, no Canvas call.
- **Absence – what if I miss a day**: pick one or more upcoming class days on the attendance page and see for every
  course of those days where that leaves you ("If you miss Mon 30.11.: … 23.1 % – above the limit"), with the
  consequence the syllabus names. Every course also shows the level after one more missed day and how many days are
  left before the 40 % removal line.
- **Course colours from Canvas**: every course carries the colour it has on the user's Canvas dashboard
  (`users/self/colors`) – as a small marker next to the course in the sidebar and wherever the course appears: deadlines,
  workload chart, projects, grades, attendance, study cards. Very dark Canvas colours are lightened on the dark page
  (same hue). A course without a Canvas colour gets a fixed one.
- `syllaai eval`: new case types `notenrechner`, `fehlzeit` and `farbe`.
- Grades are shown in two bars: the grades so far against the pass mark ("how am I doing"), and the range the final
  grade can still reach – a single "safe" bar looked like failing all year.

### Changed
- **Absence has three clearly different levels** instead of "everything red": in the green · at the limit (no free day
  left, or up to 4 points above 15 % – amber and dashed, never red; the syllabus consequence is still shown) · above the
  limit (red, from 19 %). Before, a course exactly at
  the limit looked the same as one above it. Only "above the limit" is listed under "Important"; the context page and
  the briefing use the same three levels.

### Fixed
- **First run on an account with older courses**: only courses of the current academic year are read (active enrolment
  plus classes, a hand-in or a creation date in this year). Before, last year's courses were read first and used up the
  AI time, so not all current courses were ready.
- **Study material for every course**: inside one priority the courses now take turns. Before, all chapters of the
  first course were made before the second course got one – a new user saw material for one course only.

## [0.5.0] – 2026-11-29
Found with the new eval on real data: 15 of 20 confirmed cases right before this release, 19 of 20 after (the last one is a past event whose notice was written before the fix). Every fix below has a test.

### Added
- **`syllaai eval`**: checks what Mr. Mackey shows against the user's own confirmed cases (`_system/eval_faelle.json` in the
  data folder – personal, never in the repository) and prints the hit rate plus every wrong answer. No AI call, no Canvas call.
- **Exams already written**: an exam the syllabus has no date for, but Canvas shows as graded or past, is shown as
  "written" with date and grade on the course page instead of as an upcoming exam "ca. January".
- **Contradiction warning**: a date for something in class (presentation, exam) on a day without class in the Canvas
  calendar is shown with the nearest sessions instead of being passed on silently.
- **Hand-ins without a date in Canvas** that count for the grade are listed ("no date") instead of not at all.
- **Open project questions can be ticked off** (✓ answered / ✕ not relevant) – they then leave the briefing and the context page.
- Context page for the user's Claude: grades so far, exams already written, contradictions, and the rule to record
  everything done outside Canvas (hand-in by mail, date that does not apply) in `erledigt.json`.
- macOS: Spotlight finds the app as "Mr. Mackey" (small launcher next to the real bundle).

### Fixed
- **✓/✕ on an exam now works everywhere** (workload chart, "next exam", briefing, study view, study plan) – before it only
  greyed the line on the course page. Two exams with the same name in one course (session 1 / session 2) have their own mark.
- **A stale dashboard window no longer overwrites a newer mark**: a click on an item that was marked elsewhere in the
  meantime (other device, Claude) is refused and the window shows the current state; open windows reload marks by themselves.
- **Workload chart**: a hand-in that is the exam of that day counts once; exams without an exact date are spread over the
  exam period instead of all sitting on its first day; tasks marked done no longer count.
- **Grade per course**: an exam score that Canvas reports with 0 possible points (external quiz tool) counts on the 0–20
  scale, also when the lecturer filed it in a group without weight.
- Mid-terms without a date are never moved into the final exam weeks ("Mid-Term" with a hyphen slipped through).
- **Notices**: the same news from two sources (Canvas announcement + its notification mail) is one notice; Erasmus events
  appear once (newest reminder) and not after the event day; events get time and room from the full announcement text.
- A note about the format of the mid-term is shown with the mid-term only – and on the course page, where it was missing.
- **School mail**: Canvas notification mails and login-code / account mails of other services are never stored.

## [0.4.0] – 2026-11-28
### Added
- **Automatic updates from GitHub releases (macOS)**: a device without a cloud package checks the latest release every 6 hours, verifies the SHA-256 checksum, test-starts the new code and only then replaces the running version; a broken release is never installed (#7).
- `syllaai update` – check and install right now. The context page for the user's Claude Code names the command, so "install the new update" works there too.
- `syllaai status` shows the installed version.

### Changed
- `paket_bauen.py` builds into `dist/` by default and writes `SyllaAI.zip.sha256` (#5).
- Personal names removed from comments and tests (#8).

## [0.3.0] – 2026-11-27
### Added
- **New grades in the briefing**: "📝 Neue Noten" lists grades that are new since the last briefing, exact (14,75) and on the LSB 0–20 scale with label when Canvas shows 0 points (#18).

### Fixed
- **Abgabe-Check** reads the professor's template/guideline from the course files when the Canvas description is thin – no more false "missing" points like on the SP brochure (#4).
- **Run without internet** no longer replaces the last good run or blocks other devices; the app retries after 10 minutes (#2).

## [0.2.0] – 2026-11-24
### Changed
- **New name: Mr. Mackey** (formerly SyllaAI) everywhere the user sees it – app window, briefing, notifications, calendar entries, setup, installers, Desktop shortcut (#6). Technical names (package/command `syllaai`, data folder `SyllaAI`, `SyllaAI.app`) stay for now (#9).

### Fixed
- Uninstall on macOS no longer deletes a real folder named "SyllaAI" on the Desktop – only our own link is removed.

## [0.1.1] – 2026-11-24
### Fixed
- **WhatsApp briefing** is now pasted from the clipboard and read back before sending: no more lost line breaks or duplicated text; any mismatch → field cleared, nothing sent; the user's clipboard is restored (#12, #1).
- **Lock left behind** when the Mac's hostname changed during a run: devices are identified by a stable local ID (#3).

### Added
- **Late briefing**: if all devices were off during the normal window, the morning briefing is sent until 18:00, marked "verspätet".
- CI on every change: tests on macOS 3.9 / Windows 3.11 / Linux 3.12, installer checks, secret scan.

## [0.1.0] – 2026-11-22
- Baseline: first deployed package (2026-11-22).
