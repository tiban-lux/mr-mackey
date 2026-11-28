# Changelog

All notable changes to Mr. Mackey (formerly SyllaAI). Format: [Keep a Changelog](https://keepachangelog.com/), versions: [SemVer](https://semver.org/).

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
